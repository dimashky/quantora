"""Language-model access. This is the only package allowed to import langchain or openai.

Tracing to third-party services is forced off before anything from LangChain is imported.
"""

import os

for _name in (
    "LANGSMITH_TRACING",
    "LANGCHAIN_TRACING_V2",
    "LANGSMITH_TRACING_V2",
    "LANGCHAIN_TRACING",
):
    os.environ[_name] = "false"
