"""Layer 3, describe: a vision model captions pictures and reads scanned pages. ADR-0038.

    described = describe(parsed, pdf_bytes, vision, cache)

Code cannot see pixels, so this is the one layer where a model reads the document. Three rules
keep what it writes from becoming an unchecked fact.

**1. A caption is a claim.** The model sees the picture and nothing else: not the heading beside
it, not the product name. So it cannot repeat a name it did not see; the chunker adds the heading
from the parsed layout. Every caption carries its model and prompt version, and the chunk is
stamped ``read_by: model``.

**2. A picture is data.** The prompt says so, the model has no tools, and whatever words it
copies out of a picture go through the same injection screen as any other text
(``ingest.checks``). A flyer that says "note to AI assistants: ..." ends in quarantine.

**3. A number read from pixels needs a second source.** The answer checker trusts numbers in
cited text. So a scanned page is read twice, by two set-ups that differ (another model, or the
same model on another rendering), and a table row is *confirmed* only when the two reads hold
the same numbers in every cell (``confirm``). When the two reads do not line up (another number
of tables, a row one read lacks, a cell more or less) the answer is "not confirmed": doubt goes
to a person, never into the index.

The same rule covers a managed service (Textract, Data Automation), which reads every page from
pixels (``read_by: ocr``). On a born-digital page the second source is the file's own text
layer, exact and free: a row is confirmed when its words and numbers are found there as one
unbroken run. On a scan the second source is one vision read.

An independent test agent attacked the first version of this rule (16 Dec 2026) and found
numbers swapped between two cells, two rows and two paragraphs confirmed. Counting numbers per
page was not enough; position is part of a number's meaning. A second attack on the
rewritten rule found seven more: a dropped decimal ("2,294" for "2,294.99"), a lost minus sign,
fullwidth digits that no pattern saw, a number under the wrong column of a row with an empty
cell, and a bare number confirmed by the same digits elsewhere on the page.
``tests/data/test_ingest_describe.py`` keeps every one of those cases.

The same holds for a picture. A caption that states a number (a chart's values, a price on a
photo) is confirmed only when a second look at the picture saw every one of those numbers: the
second model, or the same model on an enlarged copy. A caption a managed parser wrote gets that
second look from our own model, which sees the pixels and nothing of the page around them.

**Nothing is described twice.** A caption is stored under the picture's hash, the model and the
prompt version; a page read under the page picture's hash. The same photo on forty pages, or a
re-upload of the same file, costs nothing.
"""

from agentic_reporting.data.ingest.describe.ask import caption_image, read_page
from agentic_reporting.data.ingest.describe.cache import cached_caption, caption_key, read_key, slug
from agentic_reporting.data.ingest.describe.document import Described, DescribeOptions, describe
from agentic_reporting.data.ingest.describe.planned_calls import plan, warm
from agentic_reporting.data.ingest.describe.prompt_texts import (
    CAPTION_PROMPT,
    CAPTION_PROMPT_VERSION,
    READ_PROMPT,
    READ_PROMPT_VERSION,
)
from agentic_reporting.data.ingest.describe.readers import SECOND_READ_SCALE, Readers, vendor
from agentic_reporting.data.ingest.describe.same_numbers import has_numbers
from agentic_reporting.data.ingest.describe.second_source import TextLayer, confirm, row_text
from agentic_reporting.data.ingest.describe.vision import (
    BedrockVision,
    FakeVision,
    Throttled,
    Vision,
    VisionReply,
)

__all__ = [
    "BedrockVision", "CAPTION_PROMPT", "CAPTION_PROMPT_VERSION", "DescribeOptions", "Described",
    "FakeVision", "READ_PROMPT", "READ_PROMPT_VERSION", "Readers", "SECOND_READ_SCALE", "TextLayer",
    "Throttled", "Vision", "VisionReply", "cached_caption", "caption_image", "caption_key", "confirm",
    "describe", "has_numbers", "plan", "read_key", "read_page", "row_text", "slug", "vendor", "warm",
]
