# CaseLoop

An AI agent that keeps up as applications change.

CaseLoop is a cloud service where an AI agent does the first pass of a KYC-style application review. A reviewer uploads an application and its PDFs. The agent checks them against a fixed checklist and reports missing documents, missing fields and conflicting information, with the document and page for each finding. When a corrected document arrives, the case is reviewed again and the timeline shows which issues are resolved and which remain open.

A human reviewer approves every follow-up task. The system never decides who gets an account. All data is synthetic.

## Status

Early development. Nothing is implemented yet.

## Planned stack

Streamlit, FastAPI, MCP (Python SDK), Gemini Flash, pypdf, PostgreSQL, RabbitMQ, Google Cloud Storage, Docker Compose on a Google Compute Engine VM.

## Setup

To be written once the first working version exists.

## Limitations

- One fictional account-application checklist
- English text-based PDFs only (no OCR)
- Synthetic records only
