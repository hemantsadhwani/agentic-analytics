# Reading a PDF

Three ways to read a PDF, with one output shape (`ParsedDoc` in `../model.py`). The rest of the pipeline cannot tell which one ran
([ADR-0038](../../../../docs/adr/0038-document-ingestion-pipeline.md)).

| File | What it is | Used |
|---|---|---|
| `__init__.py` | The interface, and the choice by name | |
| `own.py` | Our own reader: `pdfplumber` for letters, lines and tables, `pdfium` for drawings of a page | **in the product** |
| `textract.py` | Amazon Textract | tested, not used |
| `bda.py` | Amazon Bedrock Data Automation | tested, not used |

**Start reading** at `__init__.py`, then `own.py`.

## The flow of `own.py`
1. Read each page's letters and lines.
2. Find the tables from the lines, and read them cell by cell.
3. Find headings by the size of their letters, and order the text as a person reads it.
4. Cut out pictures and charts, and draw a page that has no text (a scan).
5. Give everything back as one `ParsedDoc`, each piece with its page number.

How the three compare on the sample files: `python -m eval.parser_bench`, and [the evidence](../../../../docs/evidence/ingestion.md).
