import sys
import json
import requests
from PyQt5.QtWidgets import *
from PyQt5.QtCore import *

SERVER = "http://127.0.0.1:8000/chat"
SESSION_FILE = "sessions.json"


# -------------------------
# Session Manager
# -------------------------
def load_sessions():
    try:
        with open(SESSION_FILE, "r") as f:
            return json.load(f)
    except:
        return []

def save_sessions(data):
    with open(SESSION_FILE, "w") as f:
        json.dump(data, f, indent=2)


# -------------------------
# Main App
# -------------------------
class ChatApp(QWidget):
    def __init__(self):
        super().__init__()

        self.sessions = load_sessions()
        self.current_session = None

        self.setWindowTitle("Radiation AI Assistant")
        self.resize(900, 600)

        layout = QHBoxLayout()

        # -------- Sidebar --------
        self.sidebar = QVBoxLayout()

        self.new_btn = QPushButton("➕ New Chat")
        self.new_btn.clicked.connect(self.new_chat)

        self.session_list = QListWidget()
        self.session_list.itemClicked.connect(self.load_chat)

        self.sidebar.addWidget(self.new_btn)
        self.sidebar.addWidget(self.session_list)

        # -------- Chat Area --------
        self.chat_layout = QVBoxLayout()

        self.chat_box = QTextEdit()
        self.chat_box.setReadOnly(True)

        self.input_box = QLineEdit()
        self.input_box.returnPressed.connect(self.send_message)

        self.chat_layout.addWidget(self.chat_box)
        self.chat_layout.addWidget(self.input_box)

        layout.addLayout(self.sidebar, 1)
        layout.addLayout(self.chat_layout, 3)

        self.setLayout(layout)

        self.refresh_sidebar()

    # -------------------------
    def refresh_sidebar(self):
        self.session_list.clear()
        for s in self.sessions:
            self.session_list.addItem(s["title"])

    # -------------------------
    def new_chat(self):
        session = {
            "title": "New Chat",
            "messages": []
        }
        self.sessions.append(session)
        self.current_session = session
        self.chat_box.clear()
        save_sessions(self.sessions)
        self.refresh_sidebar()

    # -------------------------
    def load_chat(self, item):
        title = item.text()
        for s in self.sessions:
            if s["title"] == title:
                self.current_session = s
                break

        self.chat_box.clear()
        for m in self.current_session["messages"]:
            role = "You" if m["role"] == "user" else "AI"
            self.chat_box.append(f"{role}: {m['content']}")

    # -------------------------
    def send_message(self):
        if not self.current_session:
            return

        msg = self.input_box.text()

        # save user
        self.current_session["messages"].append({
            "role": "user",
            "content": msg
        })

        self.chat_box.append("You: " + msg)

        # call API
        res = requests.post(SERVER, json={"message": msg})
        reply = res.json()["reply"]

        # save AI
        self.current_session["messages"].append({
            "role": "ai",
            "content": reply
        })

        self.chat_box.append("AI: " + reply)

        # set title ครั้งแรก
        if self.current_session["title"] == "New Chat":
            self.current_session["title"] = msg[:20]

        save_sessions(self.sessions)
        self.refresh_sidebar()

        self.input_box.clear()


# -------------------------
app = QApplication(sys.argv)
window = ChatApp()
window.show()
sys.exit(app.exec_())