from fastapi import FastAPI, APIRouter, HTTPException
from dotenv import load_dotenv
from starlette.middleware.cors import CORSMiddleware
from motor.motor_asyncio import AsyncIOMotorClient
import os
import logging
from pathlib import Path
from pydantic import BaseModel, Field
from typing import List, Optional
import uuid
from datetime import datetime, date
import json
from enum import Enum

ROOT_DIR = Path(__file__).parent
load_dotenv(ROOT_DIR / '.env')

# MongoDB connection
mongo_url = os.environ['MONGO_URL']
client = AsyncIOMotorClient(mongo_url)
db = client[os.environ['DB_NAME']]

# Create the main app without a prefix
app = FastAPI()

# Create a router with the /api prefix
api_router = APIRouter(prefix="/api")

# Enums
class TaskStatus(str, Enum):
    TODO = "todo"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"

class TaskPriority(str, Enum):
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"

# Models
class Category(BaseModel):
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    name: str
    color: str = "#6366f1"  # Default indigo color
    created_at: datetime = Field(default_factory=datetime.utcnow)

class CategoryCreate(BaseModel):
    name: str
    color: Optional[str] = "#6366f1"

class CategoryUpdate(BaseModel):
    name: Optional[str] = None
    color: Optional[str] = None

class Task(BaseModel):
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    title: str
    description: Optional[str] = ""
    status: TaskStatus = TaskStatus.TODO
    category: Optional[str] = None  # Category ID
    priority: TaskPriority = TaskPriority.MEDIUM
    due_date: Optional[str] = None  # Store as string for MongoDB compatibility
    created_at: datetime = Field(default_factory=datetime.utcnow)
    updated_at: datetime = Field(default_factory=datetime.utcnow)

class TaskCreate(BaseModel):
    title: str
    description: Optional[str] = ""
    category: Optional[str] = None
    priority: TaskPriority = TaskPriority.MEDIUM
    due_date: Optional[str] = None  # Store as string

class TaskUpdate(BaseModel):
    title: Optional[str] = None
    description: Optional[str] = None
    status: Optional[TaskStatus] = None
    category: Optional[str] = None
    priority: Optional[TaskPriority] = None
    due_date: Optional[str] = None  # Store as string

class TaskWithCategory(BaseModel):
    task: Task
    category_name: Optional[str] = None
    category_color: Optional[str] = None

# Category endpoints
@api_router.get("/categories", response_model=List[Category])
async def get_categories():
    categories = await db.categories.find().to_list(1000)
    return [Category(**category) for category in categories]

@api_router.post("/categories", response_model=Category)
async def create_category(category_data: CategoryCreate):
    # Check if category name already exists
    existing = await db.categories.find_one({"name": category_data.name})
    if existing:
        raise HTTPException(status_code=400, detail="Category name already exists")
    
    category = Category(**category_data.dict())
    await db.categories.insert_one(category.dict())
    return category

@api_router.put("/categories/{category_id}", response_model=Category)
async def update_category(category_id: str, category_data: CategoryUpdate):
    existing = await db.categories.find_one({"id": category_id})
    if not existing:
        raise HTTPException(status_code=404, detail="Category not found")
    
    update_data = {k: v for k, v in category_data.dict().items() if v is not None}
    
    if update_data:
        await db.categories.update_one({"id": category_id}, {"$set": update_data})
    
    updated_category = await db.categories.find_one({"id": category_id})
    return Category(**updated_category)

@api_router.delete("/categories/{category_id}")
async def delete_category(category_id: str):
    existing = await db.categories.find_one({"id": category_id})
    if not existing:
        raise HTTPException(status_code=404, detail="Category not found")
    
    # Update tasks to remove this category
    await db.tasks.update_many({"category": category_id}, {"$unset": {"category": 1}})
    
    # Delete the category
    await db.categories.delete_one({"id": category_id})
    return {"message": "Category deleted successfully"}

# Task endpoints
@api_router.get("/tasks", response_model=List[TaskWithCategory])
async def get_tasks(status: Optional[TaskStatus] = None, category: Optional[str] = None, priority: Optional[TaskPriority] = None):
    filter_query = {}
    if status:
        filter_query["status"] = status
    if category:
        filter_query["category"] = category
    if priority:
        filter_query["priority"] = priority
    
    tasks = await db.tasks.find(filter_query).to_list(1000)
    
    # Enrich tasks with category information
    enriched_tasks = []
    for task_data in tasks:
        task = Task(**task_data)
        category_name = None
        category_color = None
        
        if task.category:
            category_doc = await db.categories.find_one({"id": task.category})
            if category_doc:
                category_name = category_doc["name"]
                category_color = category_doc["color"]
        
        enriched_tasks.append(TaskWithCategory(
            task=task,
            category_name=category_name,
            category_color=category_color
        ))
    
    return enriched_tasks

@api_router.post("/tasks", response_model=Task)
async def create_task(task_data: TaskCreate):
    task = Task(**task_data.dict())
    await db.tasks.insert_one(task.dict())
    return task

@api_router.put("/tasks/{task_id}", response_model=Task)
async def update_task(task_id: str, task_data: TaskUpdate):
    existing = await db.tasks.find_one({"id": task_id})
    if not existing:
        raise HTTPException(status_code=404, detail="Task not found")
    
    update_data = {k: v for k, v in task_data.dict().items() if v is not None}
    update_data["updated_at"] = datetime.utcnow()
    
    if update_data:
        await db.tasks.update_one({"id": task_id}, {"$set": update_data})
    
    updated_task = await db.tasks.find_one({"id": task_id})
    return Task(**updated_task)

@api_router.delete("/tasks/{task_id}")
async def delete_task(task_id: str):
    existing = await db.tasks.find_one({"id": task_id})
    if not existing:
        raise HTTPException(status_code=404, detail="Task not found")
    
    await db.tasks.delete_one({"id": task_id})
    return {"message": "Task deleted successfully"}

@api_router.get("/tasks/stats")
async def get_task_stats():
    total_tasks = await db.tasks.count_documents({})
    todo_tasks = await db.tasks.count_documents({"status": TaskStatus.TODO})
    in_progress_tasks = await db.tasks.count_documents({"status": TaskStatus.IN_PROGRESS})
    completed_tasks = await db.tasks.count_documents({"status": TaskStatus.COMPLETED})
    
    # High priority tasks
    high_priority_tasks = await db.tasks.count_documents({"priority": TaskPriority.HIGH, "status": {"$ne": TaskStatus.COMPLETED}})
    
    # Overdue tasks (comparing string dates)
    from datetime import date
    today = date.today().isoformat()
    overdue_tasks = await db.tasks.count_documents({
        "due_date": {"$lt": today, "$ne": None},
        "status": {"$ne": TaskStatus.COMPLETED}
    })
    
    return {
        "total_tasks": total_tasks,
        "todo_tasks": todo_tasks,
        "in_progress_tasks": in_progress_tasks,
        "completed_tasks": completed_tasks,
        "high_priority_tasks": high_priority_tasks,
        "overdue_tasks": overdue_tasks
    }

# Root endpoints
@api_router.get("/")
async def root():
    return {"message": "Task Manager API is running!"}

# Include the router in the main app
app.include_router(api_router)

app.add_middleware(
    CORSMiddleware,
    allow_credentials=True,
    allow_origins=os.environ.get('CORS_ORIGINS', '*').split(','),
    allow_methods=["*"],
    allow_headers=["*"],
)

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)

@app.on_event("shutdown")
async def shutdown_db_client():
    client.close()