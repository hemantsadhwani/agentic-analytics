# Document ingestion

A person puts a PDF in a bucket. When the file has passed every check, the chat can answer from it
([ADR-0038](../../../docs/adr/0038-document-ingestion-pipeline.md)). A file that fails changes nothing: the
version before it stays in use.

Four words used here:
- **Layer:** one stage of the work. Each writes files that the next one reads.
- **Chunk:** a short piece of a document, stamped with its source, its page and who may read it.
- **Index:** the store that the chat searches.
- **Screening:** the extra checks against a poisoned document, off by default ([ADR-0048](../../../docs/adr/0048-screen-documents-before-they-are-stored.md)).

## Start reading here
1. `steps.py`: the layers in order. `run` does all of them on one machine.
2. `model.py`: the types that pass from one layer to the next.
3. `handler.py`: the same steps in the cloud, one call each.

## The flow
1. **land:** `steps.py` notes the upload and checks its size; with screening on, `door.py` asks who sent it.
2. **parse:** `parsers/` reads text, tables and pictures out of the PDF.
3. **describe:** `describe/` lets a vision model read pictures and scans, and confirms every number.
4. **chunk and check:** `chunker.py` cuts and stamps the text, `checks.py` and `screening.py` stop bad pieces.
5. **index:** `publishing.py` swaps the new version into the index, or puts the old one back.

## The files
| File | What it is |
|---|---|
| `steps.py` | Every step of the pipeline, and `run`, which calls them one after another |
| `handler.py` | The cloud function: one step per call, picked by the state machine |
| `model.py` | The types that cross the layers |
| `workspace.py` | Where the pipeline keeps its files |
| `parsers/` | Three ways to read a PDF, with one output shape |
| `pdfpages.py` | Small PDF helpers: count, draw and read a page |
| `describe/` | Captions of pictures and reads of scanned pages, with confirmed numbers |
| `chunker.py` | A parsed document in, stamped chunks out |
| `checks.py` | The checks every chunk must pass |
| `indexer.py` | Makes the index hold exactly what a document's chunk file says |
| `publishing.py` | Swaps a checked version in, or puts the old one back |
| `versions.py` | Which versions are kept, and how an old one is made live again |
| `door.py` | What an upload must show before it is opened: type, sender, virus verdict |
| `screening.py` | Everything a document must pass between "chunked" and "indexed" |
| `doc_screen.py` | Asks a model whether a text tries to give the assistant orders |
| `screen_question.py` | The one question that model is asked, and how its reply is read |
| `hidden.py` | Finds text that a reader cannot see |
| `clash.py` | Finds a price or sales number that disagrees with our data |
| `our_numbers.py` | Our own prices and sales, for that comparison |
| `shown.py` | A stored text as a person must see it before deciding |
| `decisions.py` | A person's decisions: release, reject, take out, put back |
| `removal.py` | Takes a file, or single texts of it, out for good |
| `blocked.py` | The list of what was taken out, so that it cannot come back |
| `__main__.py` | The command: the same steps on one machine |
