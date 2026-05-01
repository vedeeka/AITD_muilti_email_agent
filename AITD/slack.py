import os
import json
import requests
import firebase_admin
from firebase_admin import credentials, firestore
from langchain_google_genai import ChatGoogleGenerativeAI

# --- CONFIG ---
SLACK_WEBHOOK_URL = ""
GOOGLE_API_KEY = ""
CERT_PATH = "/Users/vedeekaparab/Desktop/AITD/serviceAccountKey.json"

# Flag to prevent spamming old data on startup
is_initialized = False

# --- FIREBASE SETUP ---
if not firebase_admin._apps:
    cred = credentials.Certificate(CERT_PATH)
    firebase_admin.initialize_app(cred)

db = firestore.client()

# --- LLM SETUP ---
llm = ChatGoogleGenerativeAI(
    model="gemini-3-flash-preview", 
    google_api_key=GOOGLE_API_KEY
)

# --- UTILITY FUNCTIONS ---
def send_to_slack(message: str):
    """Debug version to see what Slack is saying"""
    payload = {"text": str(message)} # Ensure it's a string
    try:
        response = requests.post(SLACK_WEBHOOK_URL, json=payload, timeout=10)
        
        # This will tell us if Slack actually accepted it
        if response.status_code == 200:
            print(f"✅ Slack accepted the message! Response: {response.text}")
        else:
            print(f"❌ Slack rejected the message. Status: {response.status_code}, Error: {response.text}")
            
    except Exception as e:
        print(f"❌ Network Error: {e}")

def process_change_with_llm(data, event_type):
    """Uses LLM to turn raw DB data into exactly a 2-line Slack message"""
    employee = data.get('employee', {}).get('name', 'Unknown')
    project = data.get('project', 'Unassigned Project')
    task_name = data.get('task', {}).get('name', 'Task')
    
    # Strict prompt for 2-line format
    prompt = (
        f"Notification Type: {event_type} Assignment\n"
        f"Employee: {employee}, Project: {project}, Task: {task_name}\n\n"
        "Instruction: Write a Slack notification in exactly TWO short sentences. "
        "Line 1 should mention the person and project. Line 2 should mention the task status. "
        "Do not include any signatures, headers, or metadata. Just the two lines of text with emojis."
    )
    
    response = llm.invoke(prompt)
    
    # --- FIX FOR THE 'EXTRAS/SIGNATURE' ISSUE ---
    # If the response is a list (like in your error), we extract only the 'text' field
    content = response.content
    if isinstance(content, list):
        final_text = ""
        for part in content:
            if isinstance(part, dict) and 'text' in part:
                final_text += part['text']
            elif isinstance(part, str):
                final_text += part
        return final_text.strip()
    
    return str(content).strip()

def send_to_slack(message: str):
    """Sends only the plain text message to Slack"""
    # Ensure we are sending a clean string, not a list or object
    payload = {"text": str(message)} 
    try:
        res = requests.post(SLACK_WEBHOOK_URL, json=payload, timeout=10)
        if res.status_code == 200:
            print(f"✅ Slack Message Delivered.")
        else:
            print(f"❌ Slack Error: {res.text}")
    except Exception as e:
        print(f"❌ Connection Error: {e}")

# --- THE LISTENER ---
def on_snapshot(col_snapshot, changes, read_time):
    global is_initialized
    
    # If this is the first time the listener runs, it pulls existing data.
    # We set the flag to True and skip processing these.
    if not is_initialized:
        print(f"📦 Initial load: {len(col_snapshot)} documents found. Monitoring for future changes...")
        is_initialized = True
        return

    for change in changes:
        # Detect New Documents
        if change.type.name == 'ADDED':
            print(f"🆕 NEW Assignment: {change.document.id}")
            data = change.document.to_dict()
            slack_msg = process_change_with_llm(data, "New")
            send_to_slack(slack_msg)

        # Detect Changes to Existing Documents
        elif change.type.name == 'MODIFIED':
            print(f"📝 UPDATED Assignment: {change.document.id}")
            data = change.document.to_dict()
            slack_msg = process_change_with_llm(data, "Update")
            send_to_slack(slack_msg)

# --- MAIN ---
if __name__ == "__main__":
    print("🚀 Agent is now watching for REAL-TIME changes only...")
    
    # Path based on your screenshot: hackathon -> AITD2026 -> project_assignments
    col_query = db.collection('hackathon').document('AITD2026').collection('project_assignments')
    
    # Watch the collection
    query_watch = col_query.on_snapshot(on_snapshot)

    # Keep script running
    import time
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        print("Stopping agent...")