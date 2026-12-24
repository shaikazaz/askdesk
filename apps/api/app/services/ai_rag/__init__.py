"""The AI-native answer engine (DECISIONS D90): ANSWER_ENGINE=ai.

An LLM plans the search, reads the evidence, writes the answer and checks it. Code does what
must never depend on a model: permissions, schemas, quotes and citations, dates and sums,
limits. See pipeline.py for the steps."""
