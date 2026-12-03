import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    foundry_endpoint: str
    search_endpoint: str
    storage_endpoint: str
    embedding_deployment: str
    search_index: str
    storage_container: str
    minimum_score: float
    decision_deployment: str
    gpt_deployment: str
    transcription_deployment: str

    @classmethod
    def from_env(cls):
        required = ("FOUNDRY_ENDPOINT", "SEARCH_ENDPOINT", "STORAGE_ENDPOINT", "EMBEDDING_DEPLOYMENT")
        missing = [name for name in required if not os.environ.get(name)]
        if missing:
            raise ValueError(f"Missing environment variables: {', '.join(missing)}")
        score = float(os.environ.get("MINIMUM_VECTOR_SCORE", "0.75"))
        if not 0 <= score <= 1:
            raise ValueError("MINIMUM_VECTOR_SCORE must be between 0 and 1.")
        return cls(
            os.environ["FOUNDRY_ENDPOINT"], os.environ["SEARCH_ENDPOINT"], os.environ["STORAGE_ENDPOINT"],
            os.environ["EMBEDDING_DEPLOYMENT"], os.environ.get("SEARCH_INDEX", "ltid-synthetic-demo"),
            os.environ.get("STORAGE_CONTAINER", "synthetic-demo"), score,
            os.environ.get("DECISION_DEPLOYMENT", "Decision-1.1"),
            os.environ.get("GPT_INTENT_DEPLOYMENT", "gpt-6-luna"),
            os.environ.get("TRANSCRIPTION_DEPLOYMENT", "gpt-live-transcribe"),
        )
