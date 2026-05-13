import os
import sys
import html
import sqlite3
from pathlib import Path

import requests
from PyQt5.QtCore import QSettings, QThread, Qt, QUrl, pyqtSignal
from PyQt5.QtGui import QTextOption
from PyQt5.QtWidgets import (
    QAction,
    QApplication,
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QMenu,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from chat_storage import (
    add_message,
    clear_session_messages,
    create_session,
    delete_session,
    init_db,
    list_sessions,
    update_session_mode,
    update_session_title,
)

SERVER = "http://127.0.0.1:8000/chat_stream"
MODELS_ENDPOINT = "http://127.0.0.1:8000/models"
RAG_STATUS_ENDPOINT = "http://127.0.0.1:8000/rag/status"
RAG_REBUILD_ENDPOINT = "http://127.0.0.1:8000/rag/rebuild"
RAG_RETRIEVE_ENDPOINT = "http://127.0.0.1:8000/rag/retrieve"
CHAT_MODES = [
    ("training", "Training"),
    ("quiz", "Quiz"),
    ("scenario", "Scenario"),
    ("safety", "Safety"),
]


class Bubble(QWidget):
    def __init__(self, text, is_user):
        super().__init__()

        layout = QHBoxLayout()
        layout.setContentsMargins(8, 4, 8, 4)
        layout.setSpacing(0)

        if is_user:
            label = UserMessageText()
            label.setMinimumWidth(120)
            label.setMaximumWidth(640)
            label.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)
            label.setFrameShape(QFrame.NoFrame)
            label.setStyleSheet(
                """
                padding: 10px 12px;
                border-radius: 12px;
                background-color: #2b7cff;
                color: white;
                """
            )
        else:
            label = MessageText()
            label.setOpenExternalLinks(True)
            label.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
            label.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
            label.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            label.setFrameShape(QFrame.NoFrame)
            label.setStyleSheet(
                """
                padding: 6px 0;
                background: transparent;
                color: #f2f2f2;
                """
            )
        if hasattr(label, "document"):
            label.document().setDocumentMargin(0)
        self.set_text(label, text)

        if is_user:
            layout.addStretch(1)
            layout.addWidget(label)
        else:
            layout.addWidget(label)

        self.label = label
        self.setLayout(layout)

    @staticmethod
    def set_text(widget, text):
        widget.set_message_text(text or "")


class MessageText(QTextBrowser):
    def __init__(self):
        super().__init__()
        self.document().setDocumentMargin(0)
        self.document().defaultTextOption().setWrapMode(QTextOption.WordWrap)
        self.setSizeAdjustPolicy(QTextBrowser.AdjustToContents)

    def set_message_text(self, text):
        try:
            self.setMarkdown(text)
        except AttributeError:
            self.setPlainText(text)
        self.update_height()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.update_height()

    def update_height(self):
        viewport_width = max(360, self.viewport().width() - 4)
        self.setMinimumWidth(0)
        self.setMaximumWidth(16777215)
        text_width = viewport_width
        self.document().setTextWidth(text_width)
        document_height = int(self.document().size().height()) + 24
        self.setMinimumHeight(max(48, document_height))
        self.setMaximumHeight(max(48, document_height))


class SourceReferenceNote(QTextBrowser):
    def __init__(self):
        super().__init__()
        self.setFrameShape(QFrame.NoFrame)
        self.setOpenLinks(False)
        self.setOpenExternalLinks(False)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.document().setDocumentMargin(0)
        self.setSizeAdjustPolicy(QTextBrowser.AdjustToContents)
        self.setStyleSheet(
            """
            QTextBrowser {
                background: transparent;
                color: #9fb3c8;
                border: none;
                padding: 0 0 10px 0;
            }
            a {
                color: #d5e0ef;
                text-decoration: none;
            }
            """
        )
        self.anchorClicked.connect(self._open_reference_link)

    def set_message_text(self, text):
        self.setHtml(text or "")
        self.update_height()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.update_height()

    def update_height(self):
        viewport_width = max(360, self.viewport().width() - 4)
        self.document().setTextWidth(viewport_width)
        document_height = int(self.document().size().height()) + 10
        self.setMinimumHeight(max(28, document_height))
        self.setMaximumHeight(max(28, document_height))

    def _open_reference_link(self, url):
        local_path = url.toLocalFile()
        if not local_path:
            return
        try:
            os.startfile(local_path)
        except Exception as exc:
            QMessageBox.warning(
                self,
                "Open Source Failed",
                f"Could not open the source file.\n\nDetails: {exc}",
            )


class UserMessageText(QLabel):
    def __init__(self):
        super().__init__()
        self.setWordWrap(True)
        self.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)

    def set_message_text(self, text):
        self.setText(text or "")
        self.adjustSize()


class StreamWorker(QThread):
    chunk_received = pyqtSignal(str)
    completed = pyqtSignal(str)
    failed = pyqtSignal(str)
    stopped = pyqtSignal(str)

    def __init__(self, payload):
        super().__init__()
        self.payload = payload
        self._cancel_requested = False
        self._session = None
        self._response = None

    def stop(self):
        self._cancel_requested = True
        if self._response is not None:
            try:
                self._response.close()
            except Exception:
                pass
        if self._session is not None:
            try:
                self._session.close()
            except Exception:
                pass

    def run(self):
        full_text = ""
        try:
            self._session = requests.Session()
            self._response = self._session.post(
                SERVER,
                json=self.payload,
                stream=True,
                timeout=(10, 300),
            )
            self._response.raise_for_status()
            for chunk in self._response.iter_content(chunk_size=32):
                if self._cancel_requested:
                    self.stopped.emit(full_text.strip())
                    return
                if not chunk:
                    continue
                text = chunk.decode("utf-8", errors="ignore")
                full_text += text
                self.chunk_received.emit(full_text)
        except requests.RequestException as exc:
            if self._cancel_requested:
                self.stopped.emit(full_text.strip())
                return
            self.failed.emit(str(exc))
            return
        except Exception as exc:
            if self._cancel_requested:
                self.stopped.emit(full_text.strip())
                return
            self.failed.emit(str(exc))
            return
        finally:
            if self._response is not None:
                try:
                    self._response.close()
                except Exception:
                    pass
            if self._session is not None:
                try:
                    self._session.close()
                except Exception:
                    pass
            self._response = None
            self._session = None

        self.completed.emit(full_text.strip())


class ChatApp(QWidget):
    def __init__(self):
        super().__init__()

        init_db()
        self.settings = QSettings("LocalAISystem", "RadiationAssistant")
        self.sessions = list_sessions()
        self.current_session = None
        self.current_ai_bubble = None
        self.worker = None
        self.available_models = []
        self.stop_requested = False
        self.last_query_text = ""
        self.base_dir = Path(__file__).resolve().parent
        self.pending_references = []

        self.setWindowTitle("Radiation AI Assistant")
        self.resize(1100, 720)

        self.build_ui()
        self.load_models()
        self.refresh_sidebar()

        if self.sessions:
            self.current_session = self.sessions[0]
            self.session_list.setCurrentRow(0)
            self.set_mode_selector(self.current_session.get("mode", "training"))
            self.render_current_session()
        else:
            self.new_chat()

    def build_ui(self):
        main_layout = QHBoxLayout()

        sidebar_layout = QVBoxLayout()
        self.new_btn = QPushButton("+ New Chat")
        self.new_btn.clicked.connect(self.new_chat)

        self.mode_selector = QComboBox()
        for mode_value, mode_label in CHAT_MODES:
            self.mode_selector.addItem(mode_label, mode_value)
        self.mode_selector.currentIndexChanged.connect(self.on_mode_changed)

        self.session_list = QListWidget()
        self.session_list.itemSelectionChanged.connect(self.on_session_selected)
        self.session_list.setContextMenuPolicy(Qt.CustomContextMenu)
        self.session_list.customContextMenuRequested.connect(self.open_session_menu)

        sidebar_layout.addWidget(self.new_btn)
        sidebar_layout.addWidget(self.mode_selector)
        sidebar_layout.addWidget(self.session_list)

        self.chat_area = QVBoxLayout()
        self.chat_area.setAlignment(Qt.AlignTop)
        self.chat_area.setSpacing(2)

        self.scroll = QScrollArea()
        self.container = QWidget()
        self.container.setLayout(self.chat_area)
        self.scroll.setWidgetResizable(True)
        self.scroll.setWidget(self.container)
        self.scroll.setStyleSheet("background-color: #1e1e1e; border: none;")

        self.status_label = QLabel("Ready")
        self.status_label.setStyleSheet("color: #b8b8b8; padding: 4px;")

        self.model_selector = QComboBox()
        self.model_selector.setFixedWidth(250)
        self.model_selector.currentIndexChanged.connect(self.on_model_changed)

        self.refresh_models_btn = QPushButton("Refresh")
        self.refresh_models_btn.clicked.connect(self.load_models)
        self.refresh_models_btn.setFixedWidth(120)

        self.rebuild_kb_btn = QPushButton("Rebuild KB")
        self.rebuild_kb_btn.clicked.connect(self.rebuild_knowledge_base)
        self.rebuild_kb_btn.setFixedWidth(120)

        self.open_kb_btn = QPushButton("Open KB Folder")
        self.open_kb_btn.clicked.connect(self.open_knowledge_base_folder)
        self.open_kb_btn.setFixedWidth(140)

        self.input = QLineEdit()
        self.input.setPlaceholderText("Type your message and press Enter...")
        self.input.returnPressed.connect(self.send)

        self.action_btn = QPushButton("↑")
        self.action_btn.clicked.connect(self.handle_action_button)
        self.action_btn.setToolTip("Send")
        self.action_btn.setFixedSize(40, 40)
        self.action_btn.setStyleSheet(
            """
            QPushButton {
                border-radius: 20px;
                background-color: #2b7cff;
                color: white;
                font-size: 18px;
                font-weight: bold;
                border: none;
            }
            QPushButton:disabled {
                background-color: #4b4b4b;
                color: #cfcfcf;
            }
            """
        )

        compose_layout = QHBoxLayout()
        compose_layout.addWidget(self.input)
        compose_layout.addWidget(self.action_btn)

        model_layout = QHBoxLayout()
        model_layout.addWidget(self.model_selector)
        model_layout.addWidget(self.refresh_models_btn)
        model_layout.addWidget(self.rebuild_kb_btn)
        model_layout.addWidget(self.open_kb_btn)
        model_layout.addStretch(1)

        right_layout = QVBoxLayout()
        right_layout.addWidget(self.scroll)
        right_layout.addWidget(self.status_label)
        right_layout.addLayout(compose_layout)
        right_layout.addLayout(model_layout)

        main_layout.addLayout(sidebar_layout, 1)
        main_layout.addLayout(right_layout, 4)
        self.setLayout(main_layout)

    def refresh_sidebar(self):
        self.sessions = list_sessions()
        self.session_list.clear()
        for session in self.sessions:
            mode_label = next(
                (label for value, label in CHAT_MODES if value == session["mode"]),
                "Training",
            )
            self.session_list.addItem(f"{session['title']} [{mode_label}]")

    def sync_current_session(self):
        if not self.current_session:
            return
        current_id = self.current_session["id"]
        matched = next(
            (session for session in self.sessions if session["id"] == current_id),
            None,
        )
        if matched is not None:
            self.current_session = matched

    def clear_chat_area(self):
        while self.chat_area.count():
            item = self.chat_area.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()

    def add_bubble(self, text, is_user):
        bubble = Bubble(text, is_user)
        self.chat_area.addWidget(bubble)
        self.scroll_to_bottom()
        return bubble

    def add_reference_note(self, references):
        if not references:
            return

        note = SourceReferenceNote()
        note.set_message_text(self.build_reference_html(references))
        self.chat_area.addWidget(note)
        self.scroll_to_bottom()

    def build_reference_html(self, references):
        chips = []
        for item in references:
            source = item.get("source", "")
            if not source:
                continue
            abs_path = (self.base_dir / source).resolve()
            label = html.escape(Path(source).name or source)
            if item.get("page"):
                label += f" <span style=\"opacity:0.75;\">(p. {html.escape(str(item['page']))})</span>"
            href = QUrl.fromLocalFile(str(abs_path)).toString()
            chips.append(
                f'<a href="{href}" '
                'style="display:inline-block; margin:2px 6px 2px 0; padding:4px 10px; '
                'border-radius:999px; background-color:#243042; border:1px solid #36506c; '
                'color:#d5e0ef; text-decoration:none;">'
                f"{label}"
                "</a>"
            )
        if not chips:
            return ""
        return (
            '<div style="font-size:12px; line-height:1.6; color:#9fb3c8;">'
            '<span style="font-weight:600; margin-right:8px;">Sources:</span>'
            + "".join(chips)
            + "</div>"
        )

    def load_models(self):
        self.model_selector.clear()
        saved_model = self.settings.value("selected_model", "llama3.2:1b")
        try:
            response = requests.get(MODELS_ENDPOINT, timeout=15)
            response.raise_for_status()
            payload = response.json()
            models = payload.get("models", [])
            default_model = payload.get("default_model", "")
        except (requests.RequestException, ValueError):
            models = []
            default_model = "llama3.2:1b"

        if not models:
            models = [default_model]

        self.available_models = models
        for model_name in models:
            self.model_selector.addItem(model_name, model_name)

        selected_index = self.model_selector.findData(saved_model)
        if selected_index < 0:
            selected_index = self.model_selector.findData(default_model)
        if selected_index < 0:
            selected_index = 0
        self.model_selector.setCurrentIndex(selected_index)
        self.status_label.setText("Models refreshed")

    def rebuild_knowledge_base(self):
        try:
            response = requests.post(RAG_REBUILD_ENDPOINT, timeout=60)
            response.raise_for_status()
            payload = response.json()

            status_response = requests.get(RAG_STATUS_ENDPOINT, timeout=15)
            status_response.raise_for_status()
            status_payload = status_response.json()
        except (requests.RequestException, ValueError) as exc:
            QMessageBox.warning(
                self,
                "RAG Rebuild Failed",
                f"Could not rebuild the knowledge base.\n\nDetails: {exc}",
            )
            return

        self.status_label.setText(
            f"KB rebuilt: {payload.get('indexed_sources', 0)} files, {payload.get('indexed_chunks', 0)} chunks"
        )
        skipped_files = status_payload.get("skipped_files", [])
        skipped_summary = ""
        if skipped_files:
            skipped_summary = "\nSkipped files:\n" + "\n".join(
                f"- {item.get('source', '')}: {item.get('reason', '')}"
                for item in skipped_files[:5]
            )
        QMessageBox.information(
            self,
            "Knowledge Base Ready",
            (
                f"Indexed sources: {status_payload.get('indexed_sources', 0)}\n"
                f"Indexed chunks: {status_payload.get('indexed_chunks', 0)}\n"
                f"PDF support: {'enabled' if status_payload.get('pdf_support_enabled') else 'disabled'}\n"
                f"Docs folder: {status_payload.get('knowledge_dir', '')}"
                f"{skipped_summary}"
            ),
        )

    def open_knowledge_base_folder(self):
        try:
            response = requests.get(RAG_STATUS_ENDPOINT, timeout=15)
            response.raise_for_status()
            knowledge_dir = response.json().get("knowledge_dir", "")
        except (requests.RequestException, ValueError) as exc:
            QMessageBox.warning(
                self,
                "Open KB Folder Failed",
                f"Could not locate the knowledge base folder.\n\nDetails: {exc}",
            )
            return

        if not knowledge_dir or not os.path.isdir(knowledge_dir):
            QMessageBox.warning(self, "Open KB Folder", "Knowledge base folder was not found.")
            return

        try:
            os.startfile(knowledge_dir)
        except Exception as exc:
            QMessageBox.warning(
                self,
                "Open KB Folder Failed",
                f"Could not open the knowledge base folder.\n\nDetails: {exc}",
            )

    def fetch_references(self, query_text):
        if not query_text.strip():
            return []
        try:
            response = requests.post(
                RAG_RETRIEVE_ENDPOINT,
                json={"query": query_text, "top_k": 3},
                timeout=15,
            )
            response.raise_for_status()
            results = response.json().get("results", [])
        except (requests.RequestException, ValueError):
            return []
        return results

    def scroll_to_bottom(self):
        QApplication.processEvents()
        bar = self.scroll.verticalScrollBar()
        bar.setValue(bar.maximum())

    def ensure_session(self):
        if self.current_session is None:
            self.new_chat()
        if self.current_session is None:
            QMessageBox.warning(
                self,
                "Chat Not Ready",
                "Could not create or load a chat session. Please try again after the database is free.",
            )
            return False
        return True

    def new_chat(self):
        selected_mode = self.mode_selector.currentData() or "training"
        self.current_session = create_session(title="New Chat", mode=selected_mode)
        if self.current_session is None:
            self.current_session = {
                "id": f"temp-{selected_mode}",
                "title": "New Chat",
                "mode": selected_mode,
                "messages": [],
            }
        self.refresh_sidebar()
        self.sync_current_session()
        new_index = next(
            (index for index, session in enumerate(self.sessions) if session["id"] == self.current_session["id"]),
            -1,
        )
        if new_index >= 0:
            self.session_list.setCurrentRow(new_index)
        self.render_current_session()

    def on_session_selected(self):
        index = self.session_list.currentRow()
        if index < 0 or index >= len(self.sessions):
            return
        self.current_session = self.sessions[index]
        self.set_mode_selector(self.current_session.get("mode", "training"))
        self.render_current_session()

    def set_mode_selector(self, mode):
        index = self.mode_selector.findData(mode)
        if index >= 0:
            self.mode_selector.blockSignals(True)
            self.mode_selector.setCurrentIndex(index)
            self.mode_selector.blockSignals(False)

    def render_current_session(self):
        self.clear_chat_area()
        if not self.current_session:
            return

        for message in self.current_session["messages"]:
            is_user = message["role"] == "user"
            self.add_bubble(message["content"], is_user)
            if not is_user and message.get("references"):
                self.add_reference_note(message["references"])
        self.scroll_to_bottom()

    def build_payload(self, user_text):
        messages = []
        for message in self.current_session["messages"]:
            mapped_role = "assistant" if message["role"] == "assistant" else "user"
            messages.append({"role": mapped_role, "content": message["content"]})

        return {
            "message": user_text,
            "messages": messages,
            "mode": self.current_session.get("mode", "training"),
            "model": self.model_selector.currentData() or self.model_selector.currentText() or "llama3.2:1b",
            "use_rag": True,
        }

    def set_busy(self, busy, status_text):
        self.input.setEnabled(not busy)
        self.new_btn.setEnabled(not busy)
        self.session_list.setEnabled(not busy)
        self.mode_selector.setEnabled(not busy)
        self.model_selector.setEnabled(not busy)
        self.refresh_models_btn.setEnabled(not busy)
        self.rebuild_kb_btn.setEnabled(not busy)
        self.open_kb_btn.setEnabled(not busy)
        self.action_btn.setEnabled(True)
        if self.stop_requested:
            self.action_btn.setText("■")
            self.action_btn.setToolTip("Stopping...")
            self.action_btn.setEnabled(False)
        elif busy:
            self.action_btn.setText("■")
            self.action_btn.setToolTip("Stop")
        else:
            self.action_btn.setText("↑")
            self.action_btn.setToolTip("Send")
        self.status_label.setText(status_text)

    def send(self):
        if self.worker is not None and self.worker.isRunning():
            return

        if not self.ensure_session():
            return
        user_text = self.input.text().strip()
        if not user_text:
            return

        self.input.clear()
        self.stop_requested = False
        self.last_query_text = user_text
        self.pending_references = self.fetch_references(user_text)
        try:
            add_message(self.current_session["id"], "user", user_text)
        except sqlite3.OperationalError:
            pass
        self.current_session["messages"].append({"role": "user", "content": user_text})
        self.add_bubble(user_text, True)

        self.current_ai_bubble = self.add_bubble("...", False)
        payload = self.build_payload(user_text)

        self.worker = StreamWorker(payload)
        self.worker.chunk_received.connect(self.on_stream_chunk)
        self.worker.completed.connect(self.on_stream_complete)
        self.worker.failed.connect(self.on_stream_failed)
        self.worker.stopped.connect(self.on_stream_stopped)
        self.worker.finished.connect(self.on_worker_finished)

        self.set_busy(True, "Generating response...")
        self.worker.start()

    def on_stream_chunk(self, full_text):
        if self.current_ai_bubble:
            self.current_ai_bubble.set_text(self.current_ai_bubble.label, full_text or "...")
            self.scroll_to_bottom()

    def on_stream_complete(self, full_text):
        self.stop_requested = False
        references = self.pending_references
        reply = full_text or "No response generated."
        if self.current_ai_bubble:
            self.current_ai_bubble.set_text(self.current_ai_bubble.label, reply)

        self.current_session["messages"].append(
            {"role": "assistant", "content": reply, "references": references}
        )
        try:
            add_message(self.current_session["id"], "assistant", reply, references)
        except sqlite3.OperationalError:
            pass

        if self.current_session["title"] == "New Chat":
            self.current_session["title"] = self.current_session["messages"][0]["content"][:30]
            try:
                update_session_title(self.current_session["id"], self.current_session["title"])
            except sqlite3.OperationalError:
                pass

        self.refresh_sidebar()
        self.sync_current_session()
        current_index = next(
            (index for index, session in enumerate(self.sessions) if session["id"] == self.current_session["id"]),
            0,
        )
        self.session_list.setCurrentRow(current_index)
        self.add_reference_note(references)
        self.status_label.setText("Ready")

    def on_stream_failed(self, error_text):
        self.stop_requested = False
        self.pending_references = []
        message = (
            "Unable to generate a response.\n\n"
            "Please check that FastAPI and Ollama are running.\n\n"
            f"Details: {error_text}"
        )
        if self.current_ai_bubble:
            self.current_ai_bubble.set_text(self.current_ai_bubble.label, message)

        self.current_session["messages"].append(
            {"role": "assistant", "content": message}
        )
        try:
            add_message(self.current_session["id"], "assistant", message)
        except sqlite3.OperationalError:
            pass
        QMessageBox.warning(self, "Connection Error", message)
        self.status_label.setText("Connection error")

    def on_worker_finished(self):
        self.stop_requested = False
        self.set_busy(False, self.status_label.text())
        self.worker = None
        self.current_ai_bubble = None
        self.pending_references = []

    def on_stream_stopped(self, partial_text):
        self.stop_requested = False
        references = self.pending_references
        reply = partial_text or "Generation stopped."
        if self.current_ai_bubble:
            self.current_ai_bubble.set_text(self.current_ai_bubble.label, reply)

        if partial_text:
            self.current_session["messages"].append(
                {"role": "assistant", "content": partial_text, "references": references}
            )
            try:
                add_message(self.current_session["id"], "assistant", partial_text, references)
            except sqlite3.OperationalError:
                pass

            if self.current_session["title"] == "New Chat":
                self.current_session["title"] = self.current_session["messages"][0]["content"][:30]
                try:
                    update_session_title(self.current_session["id"], self.current_session["title"])
                except sqlite3.OperationalError:
                    pass

            self.refresh_sidebar()
            self.sync_current_session()
            current_index = next(
                (index for index, session in enumerate(self.sessions) if session["id"] == self.current_session["id"]),
                0,
            )
            self.session_list.setCurrentRow(current_index)

        self.add_reference_note(references)
        self.status_label.setText("Generation stopped")

    def handle_action_button(self):
        if self.worker is not None and self.worker.isRunning():
            self.stop_stream()
        else:
            self.send()

    def stop_stream(self):
        if self.worker is not None and self.worker.isRunning() and not self.stop_requested:
            self.stop_requested = True
            self.worker.stop()
            self.set_busy(True, "Stopping...")

    def open_session_menu(self, position):
        item = self.session_list.itemAt(position)
        if item is not None:
            self.session_list.setCurrentItem(item)

        if not self.current_session:
            return

        menu = QMenu(self)

        rename_action = QAction("Rename Chat", self)
        rename_action.triggered.connect(self.rename_current_chat)
        menu.addAction(rename_action)

        export_action = QAction("Export Chat", self)
        export_action.triggered.connect(self.export_current_chat)
        menu.addAction(export_action)

        clear_action = QAction("Clear History", self)
        clear_action.triggered.connect(self.clear_current_chat)
        menu.addAction(clear_action)

        delete_action = QAction("Delete Chat", self)
        delete_action.triggered.connect(self.delete_current_chat)
        menu.addAction(delete_action)

        menu.exec_(self.session_list.mapToGlobal(position))

    def on_mode_changed(self):
        if not self.current_session:
            return
        selected_mode = self.mode_selector.currentData() or "training"
        self.current_session["mode"] = selected_mode
        try:
            update_session_mode(self.current_session["id"], selected_mode)
        except sqlite3.OperationalError:
            pass
        self.refresh_sidebar()
        self.sync_current_session()
        current_index = next(
            (index for index, session in enumerate(self.sessions) if session["id"] == self.current_session["id"]),
            0,
        )
        self.session_list.setCurrentRow(current_index)

    def on_model_changed(self):
        selected_model = self.model_selector.currentData() or self.model_selector.currentText()
        if selected_model:
            self.settings.setValue("selected_model", selected_model)

    def rename_current_chat(self):
        if not self.current_session:
            return
        current_title = self.current_session.get("title", "New Chat")
        new_title, accepted = QInputDialog.getText(
            self,
            "Rename Chat",
            "Chat title:",
            text=current_title,
        )
        if not accepted:
            return
        new_title = new_title.strip()
        if not new_title:
            QMessageBox.information(self, "Rename Chat", "Title cannot be empty.")
            return

        try:
            update_session_title(self.current_session["id"], new_title)
        except sqlite3.OperationalError:
            pass
        self.current_session["title"] = new_title
        self.refresh_sidebar()
        self.sync_current_session()
        current_index = next(
            (index for index, session in enumerate(self.sessions) if session["id"] == self.current_session["id"]),
            0,
        )
        self.session_list.setCurrentRow(current_index)
        self.status_label.setText("Chat renamed")

    def clear_current_chat(self):
        if not self.current_session:
            return
        answer = QMessageBox.question(
            self,
            "Clear History",
            "Clear all messages in the current chat?",
        )
        if answer != QMessageBox.Yes:
            return

        try:
            clear_session_messages(self.current_session["id"])
        except sqlite3.OperationalError:
            pass
        self.refresh_sidebar()
        self.sync_current_session()
        self.render_current_session()
        current_index = next(
            (index for index, session in enumerate(self.sessions) if session["id"] == self.current_session["id"]),
            0,
        )
        self.session_list.setCurrentRow(current_index)
        self.status_label.setText("Chat history cleared")

    def delete_current_chat(self):
        if not self.current_session:
            return
        answer = QMessageBox.question(
            self,
            "Delete Chat",
            "Delete the current chat permanently?",
        )
        if answer != QMessageBox.Yes:
            return

        deleted_id = self.current_session["id"]
        try:
            delete_session(deleted_id)
        except sqlite3.OperationalError:
            pass
        self.refresh_sidebar()

        if self.sessions:
            self.current_session = self.sessions[0]
            self.session_list.setCurrentRow(0)
            self.set_mode_selector(self.current_session.get("mode", "training"))
            self.render_current_session()
        else:
            self.current_session = None
            self.clear_chat_area()
            self.new_chat()

        self.status_label.setText("Chat deleted")

    def export_current_chat(self):
        if not self.current_session:
            return

        suggested_name = f"{self.current_session['title'].replace(' ', '_')}.txt"
        file_path, selected_filter = QFileDialog.getSaveFileName(
            self,
            "Export Chat",
            suggested_name,
            "Text Files (*.txt);;JSON Files (*.json)",
        )
        if not file_path:
            return

        try:
            if selected_filter.startswith("JSON") or file_path.lower().endswith(".json"):
                self.export_as_json(file_path)
            else:
                self.export_as_text(file_path)
        except OSError as exc:
            QMessageBox.warning(self, "Export Failed", f"Could not export chat.\n\nDetails: {exc}")
            return

        self.status_label.setText(f"Exported chat to {file_path}")

    def export_as_text(self, file_path):
        with open(file_path, "w", encoding="utf-8") as handle:
            handle.write(f"Title: {self.current_session['title']}\n")
            handle.write(f"Mode: {self.current_session.get('mode', 'training')}\n\n")
            for message in self.current_session["messages"]:
                role = "You" if message["role"] == "user" else "Assistant"
                handle.write(f"{role}:\n{message['content']}\n\n")

    def export_as_json(self, file_path):
        with open(file_path, "w", encoding="utf-8") as handle:
            import json

            json.dump(self.current_session, handle, indent=2, ensure_ascii=False)


app = QApplication(sys.argv)
window = ChatApp()
window.show()
sys.exit(app.exec_())
