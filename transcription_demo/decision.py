"""Microsoft Decision API integration."""

from dataclasses import dataclass
import logging
from typing import Protocol

import httpx

logger = logging.getLogger("uvicorn.error")


INTENTS = {
    "address_change": (
        "Help with updating, correcting, verifying, or confirming a residential, mailing, "
        "or temporary address, including after a move. Recognize descriptions of the "
        "underlying need, such as having correspondence sent to a new home."
    ),
    "marriage_name_change": (
        "Help with updating the customer's or a dependent's name because of marriage, "
        "including documents, submission, status, records, or replacement cards. "
        "Recognize descriptions such as taking a spouse's surname after a wedding."
    ),
    "acupuncture_benefit": (
        "Help understanding or using insurance benefits for acupuncture, including coverage, "
        "costs, visit limits, referrals, authorization, providers, or claims. Recognize "
        "paraphrases describing the treatment rather than requiring its exact name."
    ),
    "none": (
        "The customer's request is unrelated to these categories, is only a greeting, "
        "is negated or hypothetical rather than a current request, or lacks enough "
        "context to distinguish a category. Do not force a match from an isolated keyword."
    ),
}


@dataclass(frozen=True)
class Intent:
    category: str
    probability: float


class TokenCredential(Protocol):
    def get_token(self, *scopes: str): ...


class DecisionClient:
    def __init__(
        self,
        endpoint: str,
        deployment: str,
        credential: TokenCredential,
        *,
        threshold: float = 0.8,
        usefulness_threshold: float = 0.95,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        if not endpoint.startswith("https://"):
            raise ValueError("The Foundry endpoint must use HTTPS.")
        if not deployment or not 0 <= threshold <= 1 or not 0 <= usefulness_threshold <= 1:
            raise ValueError("A deployment and probability thresholds between 0 and 1 are required.")
        self.endpoint = endpoint.rstrip("/")
        self.deployment = deployment
        self.credential = credential
        self.threshold = threshold
        self.usefulness_threshold = usefulness_threshold
        self.client = client

    async def _request(self, payload):
        import asyncio

        token = await asyncio.to_thread(
            self.credential.get_token, "https://cognitiveservices.azure.com/.default"
        )
        if self.client is not None:
            response = await self.client.post(
                f"{self.endpoint}/providers/microsoft/v1/systemone",
                headers={"Authorization": f"Bearer {token.token}"},
                json=payload,
            )
        else:
            async with httpx.AsyncClient(timeout=10) as client:
                response = await client.post(
                    f"{self.endpoint}/providers/microsoft/v1/systemone",
                    headers={"Authorization": f"Bearer {token.token}"},
                    json=payload,
                )
        response.raise_for_status()
        return response.json()

    async def classify(self, transcript: str) -> Intent | None:
        if not transcript.strip():
            return None
        payload = {
            "model": self.deployment,
            "state": transcript,
            "questions": {
                "intent": {
                    "type": "choice",
                    "instructions": (
                        "Classify the customer's current request, using the representative's "
                        "words only as context. Match the underlying meaning at the category "
                        "level, not exact words or phrases. Recognize paraphrases and requests "
                        "expressed across multiple turns. A plan, insurer, product, or brand "
                        "name is not required; missing such a name is not a reason to choose "
                        "none. Do not infer the customer's intent solely from a representative's "
                        "suggestion. Choose none for unrelated, negated, or genuinely ambiguous "
                        "requests; do not assume marriage or acupuncture from a generic name "
                        "change or general treatment question without supporting context."
                    ),
                    "criteria": INTENTS,
                }
            },
        }
        response = await self._request(payload)
        try:
            answer = response["answers"]["intent"]
            category = answer["choice"]
            probability = answer["probabilities"][category]
            if (
                answer["type"] != "choice"
                or category not in INTENTS
                or isinstance(probability, bool)
                or not isinstance(probability, (int, float))
                or not 0 <= probability <= 1
            ):
                raise ValueError("Invalid choice or probability")
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError("Invalid Decision API response") from exc
        logger.info("stage=decision category=%s probability=%.3f accepted=%s",
                    category, probability, category != "none" and probability >= self.threshold)
        if category == "none" or probability < self.threshold:
            return None
        return Intent(category, float(probability))

    async def is_useful(self, transcript: str, content: str) -> bool:
        if not transcript.strip() or not content.strip():
            raise ValueError("Transcript and content are required for relevance assessment.")
        response = await self._request({
            "model": self.deployment,
            "state": {"transcript": transcript, "content": content},
            "questions": {
                "useful": {
                    "type": "noul",
                    "instructions": (
                        "Does the content address the customer's specific request? This is a fictional demo. "
                        "A relevant mock workflow is useful even without real member-specific facts. "
                        "A different topic is not useful."
                    ),
                    "criteria": {
                        "true": "The content describes steps or information for the exact request.",
                        "false": "The content is about a different specific request or does not address it.",
                    },
                }
            },
        })
        try:
            answer = response["answers"]["useful"]
            probability = answer["noul"]
            if (
                answer["type"] != "noul"
                or isinstance(probability, bool)
                or not isinstance(probability, (int, float))
                or not 0 <= probability <= 1
            ):
                raise ValueError("Invalid relevance probability")
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError("Invalid Decision relevance response") from exc
        logger.info("stage=relevance probability=%.3f accepted=%s",
                    probability, probability >= self.usefulness_threshold)
        return probability >= self.usefulness_threshold
