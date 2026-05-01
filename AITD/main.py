import os
import re
import smtplib
import imaplib
import email
from datetime import datetime, timedelta
from email.mime.text import MIMEText
from typing import List, Type
from pydantic import BaseModel, Field
from crewai import Agent, Task, Crew, Process, LLM
from crewai.tools import BaseTool
import firebase_admin
from firebase_admin import credentials, firestore

# ==============================
# 1. CONFIG & CREDENTIALS
# ==============================
GEMINI_API_KEY = "" 
EMAIL_ADDRESS = ""
EMAIL_APP_PASSWORD = "" 
FIREBASE_JSON_PATH = "/Users/vedeekaparab/Desktop/AITD/serviceAccountKey.json"

llm = LLM(model="gemini/gemini-3-flash-preview", api_key=GEMINI_API_KEY, temperature=0.2)

if not firebase_admin._apps:
    print("🔥 [SYSTEM] Initializing Firebase...")
    cred = credentials.Certificate(FIREBASE_JSON_PATH)
    firebase_admin.initialize_app(cred)
db = firestore.client()

# ==============================
# 2. TOOL SCHEMAS
# ==============================
class QuerySchema(BaseModel):
    skill: str = Field(..., description="The skill or designation to search for.")

class AssignmentSchema(BaseModel):
    email: str = Field(..., description="Email of the employee to assign the task to.")
    employee_name: str = Field(..., description="Name of the employee.")
    task_name: str = Field(..., description="The task assigned.")
    project_name: str = Field(..., description="The name of the project.")

class EmailSchema(BaseModel):
    recipient_email: str = Field(..., description="Employee email address.")
    task_details: str = Field(..., description="Full description of the task.")

# ==============================
# 3. TOOLS WITH PRINT MESSAGES
# ==============================
class ReadClientEmailTool(BaseTool):
    name: str = "read_client_emails"
    description: str = "Reads only recent emails within a time window."

    def _run(self) -> str:
        print("🔵 [DEBUG] Checking recent emails only...")

        TIME_WINDOW_MINUTES = 30
        cutoff_time = datetime.now() - timedelta(minutes=TIME_WINDOW_MINUTES)

        try:
            mail = imaplib.IMAP4_SSL("imap.gmail.com")
            mail.login(EMAIL_ADDRESS, EMAIL_APP_PASSWORD)
            mail.select("inbox")

            # 🔥 Only fetch today's emails (reduces load a LOT)
            since_date = cutoff_time.strftime("%d-%b-%Y")
            print(f"📅 [DEBUG] Using SINCE filter: {since_date}")

            status, messages = mail.search(None, f'(SINCE "{since_date}")')

            email_ids = messages[0].split()
            email_ids.reverse()  # newest first

            emails_found = []

            for num in email_ids:
                status, data = mail.fetch(num, "(RFC822)")
                if status != "OK":
                    continue

                msg = email.message_from_bytes(data[0][1])

                # 📅 Get exact email time
                date_tuple = email.utils.parsedate_tz(msg['Date'])
                if not date_tuple:
                    continue

                email_time = datetime.fromtimestamp(
                    email.utils.mktime_tz(date_tuple)
                )

                # ⛔ STRICT TIME FILTER
                if email_time < cutoff_time:
                    print("⛔ Older than cutoff → skipping")
                    break

                subject = msg.get('subject', '')
                sender = msg.get('from', '')

                body = ""
                if msg.is_multipart():
                    for part in msg.walk():
                        if part.get_content_type() == "text/plain":
                            body = part.get_payload(decode=True).decode(errors="ignore")
                            break
                else:
                    body = msg.get_payload(decode=True).decode(errors="ignore")

                print(f"📧 Recent Email → {subject}")

                emails_found.append(
                    f"FROM: {sender}\nSUBJECT: {subject}\nCONTENT: {body}"
                )

            mail.close()
            mail.logout()

            if not emails_found:
                return "No recent emails."

            return "\n---\n".join(emails_found)

        except Exception as e:
            print(f"❌ Error: {str(e)}")
            return f"Error reading emails: {str(e)}"



class LogWorkflowReportTool(BaseTool):
    name: str = "log_workflow_report"
    description: str = "Logs the final execution summary into the database for auditing."

    def _run(
        self,
        workflow_id: str,
        workflow_name: str,
        status: str,
        triggered_by: str,
        steps_executed: int,
        steps_failed: int,
        execution_time_sec: float,
        error_message: str = ""
    ) -> str:

        print("\n📝 [LOGGING] Saving final report to Firebase...")

        try:
            log_entry = {
                "timestamp": datetime.utcnow().isoformat(),
                "workflow": {
                    "id": workflow_id,
                    "name": workflow_name
                },
                "execution": {
                    "status": status,  # SUCCESS / FAILED / PARTIAL
                    "triggered_by": triggered_by,
                    "steps_executed": steps_executed,
                    "steps_failed": steps_failed,
                    "execution_time_sec": execution_time_sec
                },
                "error": {
                    "message": error_message if status != "SUCCESS" else None
                },
                "event_type": "WORKFLOW_COMPLETION"
            }

            db.collection('hackathon') \
              .document('AITD2026') \
              .collection('logs') \
              .add(log_entry)   # use add() for auto-id cleanly

            return "Final report successfully logged in Firebase."

        except Exception as e:
            return f"Failed to log report: {str(e)}"

class QueryEmployeeTool(BaseTool):
    name: str = "find_employee_by_skill"
    description: str = "Queries Firebase to find employees matching a specific skill or designation."
    args_schema: Type[BaseModel] = QuerySchema

    def _run(self, skill: str) -> str:
        print(f"\n🔎 [DATABASE] Searching for employees with skill/designation: '{skill}'...")
        try:
            docs = db.collection('hackathon').document('AITD2026').collection("employees").stream()
            matching_employees = []
            for doc in docs:
                data = doc.to_dict()
                designation = data.get('designation', '').lower()
                skills = [s.lower() for s in data.get('skills', [])]
                
                if skill.lower() in designation or skill.lower() in skills:
                    matching_employees.append({"name": data.get("name"), "email": data.get("email")})
            
            if matching_employees:
                print(f"👥 [DATABASE] Found {len(matching_employees)} match(es) for '{skill}'.")
            else:
                print(f"⚠️ [DATABASE] No employees found for '{skill}'.")
                
            return str(matching_employees) if matching_employees else f"No employee found for: {skill}"
        except Exception as e:
            print(f"❌ [DATABASE] Query Error: {str(e)}")
            return f"Query Error: {str(e)}"

class FirebaseAssignmentTool(BaseTool):
    name: str = "store_assignment_in_firebase"
    description: str = "Stores detailed task assignment data in Firebase."
    args_schema: Type[BaseModel] = AssignmentSchema

    def _run(self, employee_name: str, task_name: str, project_name: str,email: str) -> str:
        print(f"\n💾 [FIREBASE] Storing detailed assignment...")

        try:
            # 🔥 Generate smarter metadata
            assignment_data = {
                "project": project_name,
                "approved": False,

                # 👤 Employee Details
                "employee": {
                    "name": employee_name,
                    "email": email,
                },

                # 🧠 Task Details
                "task": {
                    "name": task_name,
                    "description": f"Task assigned for project {project_name}",
                    "required_skill": task_name,  # improve later from LLM
                    "priority": "Medium",  # can be dynamic later
                    "status": "Assigned",
                    "progress": 0  # %
                },

                # ⏱ Metadata
                "metadata": {
                    "assigned_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                    "assigned_by": "AI Operations Manager",
                    "estimated_hours": 8,  # can be LLM generated later
                }
            }

            doc = db.collection('hackathon') \
              .document('AITD2026') \
              .collection('project_assignments') \
              .document()
            doc.set(assignment_data)

            print(f"✅ [FIREBASE] Detailed record stored successfully {doc.id}")

            return f"Stored detailed assignment for {employee_name}"

        except Exception as e:
            print(f"❌ [FIREBASE] Error: {str(e)}")
            return f"Database error: {str(e)}"

class SendWorkEmailTool(BaseTool):
    name: str = "send_work_assignment_email"
    description: str = "Sends a task notification email to the assigned employee."
    args_schema: Type[BaseModel] = EmailSchema

    def _run(self, recipient_email: str, task_details: str) -> str:
        msg = MIMEText(f"""
    Hello,

    You have been assigned a new task.

    {task_details}

    Please start working on it immediately.

    Regards,
    AI Operations Manager
    """)
        try:
            msg = MIMEText(task_details)
            msg["Subject"] = "🚨 NEW TASK ASSIGNMENT"
            msg["From"] = EMAIL_ADDRESS
            # msg["To"] = recipient_email
            msg["To"] = "vedeekaparab9999@gmail.com"

            server = smtplib.SMTP("smtp.gmail.com", 587)
            server.starttls()
            server.login(EMAIL_ADDRESS, EMAIL_APP_PASSWORD)
            server.sendmail(EMAIL_ADDRESS, [recipient_email], msg.as_string())
            server.quit()
            print(f"🚀 [MAILER] Email successfully sent to {recipient_email}!")
            return f"Email sent successfully to {recipient_email}"
        except Exception as e:
            print(f"❌ [MAILER] Failed to send email: {str(e)}")
            return f"Email failed: {str(e)}"

# ==============================
# 4. AGENTS & TASKS (Logic remains same)
# ==============================

project_analyst = Agent(
    role="Client Project Analyst",
    goal="Extract project requirements and required professional roles from recent emails.",
    backstory="Expert at parsing client requirements. You extract the Project Name and identify which roles are needed.",
    tools=[ReadClientEmailTool()],
    llm=llm,
    verbose=True
)

resource_manager = Agent(
    role="Resource Manager",
    goal="Find the best employees in the database for each role identified.",
    backstory="You search the employee database using specific skills or designations to find the right person for each task.",
    tools=[QueryEmployeeTool()],
    llm=llm,
    verbose=True
)

operations_executor = Agent(
    role="Operations Executor",
    goal="Assign tasks, notify employees, and log the final summary report into the database.", # Updated goal
    backstory="The final step. You take the assignments, notify employees, record data, and create a permanent log of the session.",
    tools=[SendWorkEmailTool(), FirebaseAssignmentTool(), LogWorkflowReportTool()], # Added tool here
    llm=llm,
    verbose=True
)

analyze_inbox_task = Task(
    description=(
        "Read recent emails and extract:\n"
        "1. Project Name\n"
        "2. Break the project into MULTIPLE SPECIFIC TASKS\n"
        "3. For each task define:\n"
        "- task_name\n"
        "- required_skill\n"
        "- short_description\n\n"
        "Return JSON format like:\n"
        "{\n"
        "  'project': 'Project Name',\n"
        "  'tasks': [\n"
        "    {'task': 'Build API', 'skill': 'Backend', 'desc': 'Create REST APIs'},\n"
        "    {'task': 'UI Design', 'skill': 'Flutter', 'desc': 'Design mobile UI'}\n"
        "  ]\n"
        "}"
    ),
    expected_output="Structured JSON with project and tasks",
    agent=project_analyst
)

matching_task = Task(
    description=(
        "For EACH task:\n"
        "- Use the skill field\n"
        "- Find best employee\n"
        "- Return mapping like:\n\n"
        "{\n"
        "  'project': 'Project Name',\n"
        "  'assignments': [\n"
        "    {\n"
        "      'task': 'Build API',\n"
        "      'employee': 'John',\n"
        "      'email': 'john@gmail.com',\n"
        "      'desc': 'Create REST APIs'\n"
        "    }\n"
        "  ]\n"
        "}"
    ),
    expected_output="Detailed assignment mapping",
    agent=resource_manager,
    context=[analyze_inbox_task]
)

execution_task = Task(
    description=(
        "1. Send task emails to every assigned employee.\n"
        "2. Log individual assignments in Firebase.\n"
        "3. Generate a final summary of all actions taken and use the 'log_workflow_report' tool to save this final summary into the database."
    ),
    expected_output="Final status report of emails sent, database logs created, and the execution summary stored in the logs collection.",
    agent=operations_executor,
    context=[matching_task]
)

# ==============================
# 5. EXECUTION
# ==============================

workforce_crew = Crew(
    agents=[project_analyst, resource_manager, operations_executor],
    tasks=[analyze_inbox_task, matching_task, execution_task],
    process=Process.sequential,
    verbose=True
)

if __name__ == "__main__":
    print("\n--- 🤖 AI OPERATIONS MANAGER STARTING ---\n")
    result = workforce_crew.kickoff()
    print("\n--- 📝 FINAL WORKFLOW REPORT ---\n")
    print(result)