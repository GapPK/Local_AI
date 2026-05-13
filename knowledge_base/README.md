# Knowledge Base

Put your local training documents in [docs](D:\PythonCode\Local_AI_System\knowledge_base\docs).

Supported file types:
- `.txt`
- `.md`
- `.csv`
- `.json`
- `.pdf` for text-based PDFs when `pypdf` is installed

Suggested content:
- radiation safety manuals
- SOPs
- machine operation guides
- positioning notes
- quality control checklists
- training scenarios

After adding or updating files, use the `Rebuild KB` button in the app to refresh the RAG index.

Note:
- Text-based PDFs are supported.
- Scanned PDFs still need OCR and are not handled by this version.
- If PDF files are skipped during indexing, install `pypdf` with `pip install pypdf`.
