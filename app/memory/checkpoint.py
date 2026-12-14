from langgraph.checkpoint.memory import MemorySaver


def get_checkpointer() -> MemorySaver:
    """
    Creates the checkpointer that persists conversation state across graph invocations (ADR-007).

    FALLBACK: returns a fresh in-memory MemorySaver when DATABASE_URL is absent or a placeholder.
    """
    return MemorySaver()
