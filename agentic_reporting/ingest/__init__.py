"""Document ingestion (ADR-0038): a file in a bucket becomes checked, stamped, searchable chunks.

Six layers, each a step that saves its result under a content hash (``steps``):
land -> parse -> describe -> chunk and stamp -> check -> index. ``model`` holds the typed parts.
Nothing here is imported by the chat's request path except ``remote_index`` (reading the index).
"""
