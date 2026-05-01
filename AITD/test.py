import firebase_admin
from firebase_admin import credentials, firestore
import re

# ------------------ FIREBASE SETUP ------------------
cred = credentials.Certificate("serviceAccountKey.json")
firebase_admin.initialize_app(cred)
db = firestore.client()

# ------------------ PARSER ------------------

def parse_firestore_txt(file_path):
    with open(file_path, "r", encoding="utf-8") as f:
        lines = f.readlines()

    root = {}
    stack = []  # keeps track of nesting

    for line in lines:
        line = line.rstrip()

        if not line.strip():
            continue

        # indentation level
        level = len(line) - len(line.lstrip())
        line = line.strip()

        # remove "|--"
        line = re.sub(r'^\|--\s*', '', line)

        # adjust stack
        while stack and stack[-1]["level"] >= level:
            stack.pop()

        parent = stack[-1]["node"] if stack else root

        # ------------------ COLLECTION ------------------
        if line.startswith("Collection:"):
            col_name = line.split("Collection:")[1].strip()

            if "collections" not in parent:
                parent["collections"] = {}

            parent["collections"][col_name] = {}
            node = parent["collections"][col_name]

            stack.append({"level": level, "node": node})

        # ------------------ DOCUMENT ------------------
        elif line.startswith("Document ID:"):
            doc_id = line.split("Document ID:")[1].strip()

            parent[doc_id] = {}
            node = parent[doc_id]

            stack.append({"level": level, "node": node})

        # ------------------ FIELD ------------------
        elif ":" in line:
            key, value = line.split(":", 1)
            key = key.strip()
            value = value.strip().strip('"')

            # detect array
            if "[Array" in key:
                key = key.split("[")[0].strip()
                parent[key] = []
                node = parent[key]
                stack.append({"level": level, "node": node})

            # detect map
            elif "(Map)" in key:
                key = key.replace("(Map)", "").strip()
                parent[key] = {}
                node = parent[key]
                stack.append({"level": level, "node": node})

            # normal field
            else:
                # try type conversion
                if value.isdigit():
                    value = int(value)
                elif value.lower() in ["true", "false"]:
                    value = value.lower() == "true"

                parent[key] = value

        # ------------------ ARRAY ELEMENT ------------------
        elif re.match(r"\[\d+\]", line):
            value = line.split("]", 1)[1].strip()
            value = value.strip('"')

            if isinstance(parent, list):
                parent.append(value)

    return root


# ------------------ UPLOAD ------------------
def upload_to_firestore(parsed_data):
    ROOT_COLLECTION = "hackathon"
    ROOT_DOC = "AITD2026"

    root_ref = db.collection(ROOT_COLLECTION).document(ROOT_DOC)

    def upload_collection(collection_name, collection_data, parent_ref):
        for doc_id, doc_data in collection_data.items():

            if doc_id == "collections":
                continue

            doc_ref = parent_ref.collection(collection_name).document(doc_id)

            subcollections = doc_data.pop("collections", {})

            doc_ref.set(doc_data)
            print(f"✅ Uploaded: {collection_name}/{doc_id}")

            # recursively upload subcollections
            for subcol_name, subcol_data in subcollections.items():
                upload_collection(subcol_name, subcol_data, doc_ref)

    # 🔥 KEY CHANGE: start inside hackathon/AITD2026
    for col_name, col_data in parsed_data.get("collections", {}).items():
        upload_collection(col_name, col_data, root_ref)

# ------------------ RUN ------------------

file_path = "db.txt"

parsed = parse_firestore_txt(file_path)

print("✅ Parsed successfully")

upload_to_firestore(parsed)

print("🚀 Upload complete")