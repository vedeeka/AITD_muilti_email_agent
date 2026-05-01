import firebase_admin
from firebase_admin import credentials, firestore
import google.generativeai as genai
import json
import time
import re
from datetime import datetime

# ------------------ SETUP ------------------ #

# Use a service account key file
cred = credentials.Certificate("serviceAccountKey.json")
firebase_admin.initialize_app(cred)
db = firestore.client()

# SECURITY: Ideally use environment variables for keys!
genai.configure(api_key="") 
# Updated to a valid model name
model = genai.GenerativeModel('gemini-3-flash-preview')

# ------------------ UTILS ------------------ #

def serialize_firestore_data(data):
    if isinstance(data, dict):
        return {k: serialize_firestore_data(v) for k, v in data.items()}
    elif isinstance(data, list):
        return [serialize_firestore_data(v) for v in data]
    elif isinstance(data, datetime):
        return data.isoformat()
    return data

def extract_json(text):
    """Robustly extract JSON from Gemini's response."""
    try:
        # Use regex to find content between ```json and ```
        match = re.search(r'```json\s*(.*?)\s*```', text, re.DOTALL)
        json_str = match.group(1) if match else text
        return json.loads(json_str)
    except Exception as e:
        print(f"❌ JSON Parsing Error: {e}")
        return None

# ------------------ EMPLOYEE MATCHING ------------------ #

def get_best_employee(required_skill):
    """Matches skill keyword and selects least busy employee."""
    employees_ref = db.collection('hackathon').document('AITD2026').collection('employees')
    
    employees = []
    for doc in employees_ref.stream():
        data = doc.to_dict()
        employees.append({
            "id": doc.id,
            "name": data.get("name"),
            "skills": [s.lower() for s in data.get("skills", [])],
            "current_tasks": data.get("current_tasks", 0)
        })

    if not employees:
        return None

    # Try to find someone with the specific skill
    qualified = [e for e in employees if required_skill.lower() in e["skills"]]
    
    if qualified:
        # Return the one with the lowest task count
        return min(qualified, key=lambda x: x["current_tasks"])
    
    # Fallback: Just return the least busy person overall
    return min(employees, key=lambda x: x["current_tasks"])

# ------------------ GEMINI: SUBTASK DIVISION ------------------ #

def divide_into_subtasks(task_data):
    prompt = f"""
    Break this task into actionable subtasks for a technical team.
    
    TASK DATA:
    {json.dumps(serialize_firestore_data(task_data), indent=2)}

    Return ONLY a JSON object in this format:
    {{
        "subtasks": [
            {{
                "title": "Short title",
                "description": "Clear description",
                "estimated_hours": 5,
                "required_skill": "python/frontend/etc"
            }}
        ]
    }}
    """

    try:
        response = model.generate_content(prompt)
        return extract_json(response.text)
    except Exception as e:
        print(f"❌ Gemini Subtask Error: {e}")
        return None

# ------------------ HANDLERS ------------------ #

def handle_issue(change):
    # Only process NEW or UPDATED issues that aren't 'processed'
    issue_doc = change.document
    issue_data = issue_doc.to_dict()

    if issue_data.get("status") == "processed":
        return

    print(f"🔎 Processing Issue: {issue_doc.id}")

    assignment_id = issue_data.get('doc') # Assuming this is the ID of the assignment to update
    if not assignment_id:
        return

    try:
        assignment_ref = db.collection('hackathon').document('AITD2026') \
                           .collection('project_assignments').document(assignment_id)

        # Update the assignment based on the issue
        assignment_ref.update({
            'task.status': "Blocked",
            'task.priority': "High",
            'metadata.last_ai_update': firestore.SERVER_TIMESTAMP,
            'task.internal_notes': f"AI Flagged: {issue_data.get('message')}"
        })

        # Mark issue as processed
        issue_doc.reference.update({
            "status": "processed",
            "processed_at": firestore.SERVER_TIMESTAMP
        })
        print(f"✅ Issue {issue_doc.id} linked to Assignment {assignment_id}")
    except Exception as e:
        print(f"❌ Error handling issue: {e}")

def handle_queue(change):
    queue_doc = change.document
    queue_data = queue_doc.to_dict()

    # CRITICAL: Ignore if already processed to avoid infinite loops
    if queue_data.get("status") == "processed" or queue_data.get("status") == "processing":
        return

    print(f"📦 Processing Queue Item: {queue_doc.id}")

    # Mark as processing immediately
    queue_doc.reference.update({"status": "processing"})

    # 1. AI Task Breakdown
    result = divide_into_subtasks(queue_data)
    if not result or "subtasks" not in result:
        print("❌ Failed to divide task.")
        queue_doc.reference.update({"status": "failed"})
        return

    subtasks = result.get("subtasks", [])

    for sub in subtasks:
        # 2. Find Employee
        emp = get_best_employee(sub.get("required_skill", ""))
        
        if not emp:
            print(f"⚠️ No employee found for skill: {sub.get('required_skill')}")
            continue

        # 3. Create Assignment
        new_assignment = {
            "employee": {
                "id": emp["id"],
                "name": emp["name"]
            },
            "metadata": {
                "assigned_at": datetime.now().isoformat(),
                "estimated_hours": sub.get("estimated_hours", 0),
                "last_ai_update": firestore.SERVER_TIMESTAMP
            },
            "project": queue_data.get("project", "General"),
            "task": {
                "name": sub.get("title"),
                "description": sub.get("description"),
                "priority": queue_data.get("priority", "Medium"),
                "progress": 0,
                "required_skill": sub.get("required_skill"),
                "status": "In Progress"
            }
        }

        db.collection('hackathon').document('AITD2026').collection('project_assignments').add(new_assignment)
        print(f"✅ Created assignment for {emp['name']} - Task: {sub.get('title')}")
        # 4. Increment Load
        db.collection('hackathon').document('AITD2026').collection('employees').document(emp["id"]).update({
            "current_tasks": firestore.Increment(1)
        })

    # Mark Queue Item as Complete
    queue_doc.reference.update({
        "status": "processed",
        "processed_at": firestore.SERVER_TIMESTAMP
    })
    print(f"✅ Queue item {queue_doc.id} split into {len(subtasks)} subtasks.")

# ------------------ LISTENERS ------------------ #

def issue_listener(col_snapshot, changes, read_time):
    for change in changes:
        if change.type.name in ['ADDED', 'MODIFIED']:
            handle_issue(change)

def queue_listener(col_snapshot, changes, read_time):
    for change in changes:
        if change.type.name in ['ADDED', 'MODIFIED']:
            handle_queue(change)

# ------------------ MAIN ------------------ #

if __name__ == "__main__":
    print("🚀 System Running. Watching Firestore...")

    issues_ref = db.collection('hackathon').document('AITD2026').collection('issues')
    queue_ref = db.collection('hackathon').document('AITD2026').collection('queue')

    # Start watching
    issues_watch = issues_ref.on_snapshot(issue_listener)
    queue_watch = queue_ref.on_snapshot(queue_listener)

    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        print("🛑 Shutdown initiated...")
        issues_watch.unsubscribe()
        queue_watch.unsubscribe()