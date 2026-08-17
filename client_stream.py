import html
import os
import sys
from pathlib import Path

import requests
from PyQt5.QtCore import QThread, Qt, QUrl, pyqtSignal
from PyQt5.QtGui import QTextOption
from PyQt5.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

SERVER = "http://192.168.221.1:8000/chat_stream"
RAG_RETRIEVE_ENDPOINT = "http://192.168.221.1:8000/rag/retrieve"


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
        self.document().setTextWidth(viewport_width)
        document_height = int(self.document().size().height()) + 24
        self.setMinimumHeight(max(48, document_height))
        self.setMaximumHeight(max(48, document_height))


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

        self.current_ai_bubble = None
        self.worker = None
        self.stop_requested = False
        self.last_query_text = ""
        self.base_dir = Path(__file__).resolve().parent
        
        self.messages = []

        self.setWindowTitle("Radiation AI Assistant")
        self.resize(1100, 720)

        self.build_ui()

    def build_ui(self):
        main_layout = QHBoxLayout()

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

        right_layout = QVBoxLayout()
        right_layout.addWidget(self.scroll)
        right_layout.addWidget(self.status_label)
        right_layout.addLayout(compose_layout)

        main_layout.addLayout(right_layout, 1)
        self.setLayout(main_layout)

    def add_bubble(self, text, is_user):
        bubble = Bubble(text, is_user)
        self.chat_area.addWidget(bubble)
        self.scroll_to_bottom()
        return bubble

    def scroll_to_bottom(self):
        QApplication.processEvents()
        bar = self.scroll.verticalScrollBar()
        bar.setValue(bar.maximum())

    def clear_chat_area(self):
        while self.chat_area.count():
            item = self.chat_area.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()

    def set_busy(self, busy, status_text):
        self.input.setEnabled(not busy)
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

    def build_payload(self, user_text):
        messages = [{"role": msg["role"], "content": msg["content"]} for msg in self.messages]
        return {
            "message": user_text,
            "messages": messages,
            "mode": "training",
            "model": "llama3.2:1b",
            "use_rag": True,
        }

    def send(self):
        if self.worker is not None and self.worker.isRunning():
            return

        user_text = self.input.text().strip()
        if not user_text:
            return

        self.input.clear()
        self.stop_requested = False
        self.last_query_text = user_text
        
        self.messages.append({"role": "user", "content": user_text})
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
        
        reply = full_text or "No response generated."
        if self.current_ai_bubble:
            self.current_ai_bubble.set_text(self.current_ai_bubble.label, reply)
        self.messages.append({"role": "assistant", "content": reply})
        
        self.status_label.setText("Ready")

    def on_stream_failed(self, error_text):
        self.stop_requested = False
        
        message = (
            "Unable to generate a response.\n\n"
            "Please check that FastAPI and Ollama are running.\n\n"
            f"Details: {error_text}"
        )
        if self.current_ai_bubble:
            self.current_ai_bubble.set_text(self.current_ai_bubble.label, message)
        QMessageBox.warning(self, "Connection Error", message)
        self.status_label.setText("Connection error")

    def on_worker_finished(self):
        self.stop_requested = False
        self.set_busy(False, self.status_label.text())
        self.worker = None
        self.current_ai_bubble = None
        

    def on_stream_stopped(self, partial_text):
        self.stop_requested = False
        
        reply = partial_text or "Generation stopped."
        if self.current_ai_bubble:
            self.current_ai_bubble.set_text(self.current_ai_bubble.label, reply)
        if partial_text:
            self.messages.append({"role": "assistant", "content": partial_text})
        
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


app = QApplication(sys.argv)
window = ChatApp()
window.show()
sys.exit(app.exec_())
