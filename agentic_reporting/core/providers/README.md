# Model calls

A **provider** is the one piece of code between the product and a model. Every model call goes through one, so any model can be
swapped without a change in an agent ([ADR-0004](../../../docs/adr/0004-provider-agnostic-and-private-mode.md)).

## Start reading here
1. `base.py`: the contract. One method, `complete`: a prompt and a shape in, a typed reply with its cost out.
2. `router.py`: which provider the environment asks for. Without `LLM_PROVIDER` it is the offline one.
3. `converse_provider.py`: the one that runs in the product.

## The flow
1. An agent asks `router.py` for a provider, by the settings `LLM_PROVIDER` and `LLM_MODEL`.
2. `complete` sends the prompt. With a shape (`schema`), the model must fill in that form.
3. The reply is read into the typed form. One that does not fit raises an error; it is never guessed.
4. `pricing.py` turns the tokens into dollars.
5. When the model is busy or down, `backup.py` asks a second model once.

## The files
| File | What it is |
|---|---|
| `base.py` | The contract, and helpers that all share |
| `router.py` | Picks the provider |
| `converse_provider.py` | Any model on Amazon Bedrock |
| `backup.py` | One try with a second model |
| `ollama_provider.py` | A model on your own computer |
| `openai_compat_provider.py` | A model you serve yourself, with the common web interface |
| `pricing.py` | Prices for a million tokens |
| `model_names.py` | The name a visitor sees for a model |
| `fake.py` | Offline: writes plain sentences from the facts in the prompt |
| `testing.py` | Offline: gives the replies a test wrote down |

The call of the tuned question reader is not here. Only the chat's question reader needs it: `plain_json.py` and `fallback.py` are in [`agents/sales_chat/`](../../agents/sales_chat/README.md).
