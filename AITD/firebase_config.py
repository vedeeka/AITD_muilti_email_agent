import firebase_admin
from firebase_admin import credentials, firestore

# Initialize Firebase
cred = credentials.Certificate("serviceAccountKey.json")
firebase_admin.initialize_app(cred)

db = firestore.client()

# Helper to get employee data (The 'Qualification' check)
def get_employee_by_skill(skill):
    docs = db.collection('employees').where('skills', 'array_contains', skill).stream()
    return [doc.to_dict() for doc in docs]