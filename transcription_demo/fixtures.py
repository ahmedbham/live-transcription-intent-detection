"""Generate entirely fictional demonstration scenarios."""

import json
import subprocess
import tempfile
import wave
from pathlib import Path

TOPICS = {
    "address_change": [
        ("moving within the state", "I moved within the state. How do I update my Medicare Advantage address?"),
        ("moving to another state", "I am moving to another state. How do I change my Medicare Advantage address?"),
        ("mailing address", "Can I update the mailing address for my Medicare Advantage plan?"),
        ("temporary address", "How do I add a temporary address to my Medicare Advantage account?"),
        ("address verification", "What verification is needed to change my Medicare Advantage address?"),
        ("effective date", "When will my Medicare Advantage address change take effect?"),
        ("address correction", "My Medicare Advantage address is incorrect. How can I correct it?"),
        ("household members", "Can I change the Medicare Advantage address for other household members?"),
        ("online change", "Can I change my Medicare Advantage address online?"),
        ("confirmation", "How will I know my Medicare Advantage address was updated?"),
    ],
    "marriage_name_change": [
        ("required documents", "I got married. What documents do I need to change my name for Concierge?"),
        ("submission", "I got married. How can I submit my new name to Concierge?"),
        ("processing time", "How long does Concierge take to process my name change after marriage?"),
        ("member card", "I changed my name after marriage. Can Concierge issue a new card?"),
        ("online update", "Can I update my married name online for my Concierge coverage?"),
        ("legal name", "How does Concierge verify my legal name after marriage?"),
        ("dependent update", "Can Concierge update a dependent's name after marriage?"),
        ("confirmation", "Will Concierge confirm my name change after marriage?"),
        ("existing appointments", "After marriage, will a Concierge name change affect existing appointments?"),
        ("records mismatch", "My records show my old name after marriage. How can Concierge correct them?"),
    ],
    "acupuncture_benefit": [
        ("coverage", "Does my IFP plan cover acupuncture?"),
        ("visit limit", "How many acupuncture visits does my IFP plan allow?"),
        ("copay", "What is my IFP copay for acupuncture?"),
        ("referral", "Does my IFP plan require a referral for acupuncture?"),
        ("prior authorization", "Is prior authorization required for acupuncture under my IFP plan?"),
        ("network providers", "How do I find an in-network acupuncture provider for IFP?"),
        ("deductible", "Does the IFP deductible apply to acupuncture?"),
        ("out-of-network", "Does my IFP plan cover out-of-network acupuncture?"),
        ("claims", "How do I submit an acupuncture claim for my IFP plan?"),
        ("remaining visits", "How can I check my remaining acupuncture visits on my IFP plan?"),
    ],
}

GUIDANCE = {
    "address_change": [
        "Confirm the new street address, city, state, and ZIP, then update the residential address and send a mock confirmation.",
        "Record the destination state and move date; flag the fictional plan for a service-area review before updating the address.",
        "Ask for the new mailing address and confirm whether the residential address stays unchanged before saving it.",
        "Record the temporary address and the requested start and end dates; schedule a mock review when it expires.",
        "Verify the caller using the demo identity workflow and record the address evidence required by the fictional process.",
        "Capture the requested effective date, show it to the caller, and confirm the date in the mock change record.",
        "Compare the existing address with the corrected address and confirm each changed field before saving.",
        "Identify which fictional household members are affected and record a separate update for each authorized member.",
        "Direct the caller to the fictional member portal profile page and have them review the address before submission.",
        "Check the mock change status and provide the fictional confirmation reference to the caller.",
    ],
    "marriage_name_change": [
        "Explain that the fictional workflow requests a marriage document and identity verification before recording the name change.",
        "Direct the caller to the fictional secure submission channel and record when the request was received.",
        "Check the mock request status and provide the processing estimate shown in the fictional workflow.",
        "Update the demo member record first, then submit a request for a replacement card showing the updated name.",
        "Direct the member to the fictional profile page to submit a name change and supporting documents.",
        "Compare the requested name with the fictional identity evidence and flag mismatches for manual review.",
        "Confirm the caller's authority to act for the dependent, then create a separate mock name-change request.",
        "Review the mock request status and send the confirmation through the member's chosen fictional contact channel.",
        "Check the demo appointment records and flag name mismatches for the scheduling team to review.",
        "Compare the old and new names in the mock member record, correct the mismatch, and document the update.",
    ],
    "acupuncture_benefit": [
        "Review the fictional plan's acupuncture benefit and explain that actual coverage requires checking the member's plan documents.",
        "Look up the fictional plan's visit limit and the number of visits already used before explaining the remaining balance.",
        "Check the fictional plan's acupuncture cost-sharing field and whether the selected provider is in network.",
        "Review the fictional referral requirement and direct the caller to the mock referral process if one is needed.",
        "Check the fictional authorization rule and route a required request through the mock authorization workflow.",
        "Use the fictional provider directory, filter for acupuncture and the member's area, and confirm network status.",
        "Review whether the fictional acupuncture benefit is subject to the deductible and check its demo balance.",
        "Check the fictional out-of-network benefit and explain any mock coverage restrictions and cost sharing.",
        "Direct the caller to the fictional claims form and document the provider, service date, and requested supporting materials.",
        "Check the fictional benefit allowance and paid visit history, then report the remaining demo visits.",
    ],
}


def scenarios():
    for category, topics in TOPICS.items():
        for index, (topic, question) in enumerate(topics, 1):
            identifier = f"{category}-{index:02}"
            yield {
                "id": identifier,
                "category": category,
                "topic": topic,
                "question": question,
                "title": f"Demo guide: {topic}",
                "content": (
                    f"Synthetic training content about {topic} for {category.replace('_', ' ')}. "
                    f"Question: {question} {GUIDANCE[category][index - 1]} "
                    "This is fictional guidance, not a real benefit determination or policy."
                ),
                "delay_seconds": 1 + (index % 5) * 2,
            }


def generate(output: Path, records=None) -> None:
    records = list(scenarios() if records is None else records)
    if not records:
        raise ValueError("At least one scenario is required.")
    names = [record["id"] for record in records]
    if len(set(names)) != len(names) or any(
        not isinstance(name, str) or not name
        or any(ch not in "abcdefghijklmnopqrstuvwxyz0123456789-_" for ch in name) for name in names
    ):
        raise ValueError("Scenario IDs must be unique and contain only lowercase letters, digits, hyphens, or underscores.")
    if any(type(record["delay_seconds"]) is not int or not 0 <= record["delay_seconds"] <= 60 for record in records):
        raise ValueError("Scenario delays must be whole seconds between 0 and 60.")
    output.mkdir(parents=True, exist_ok=True)
    manifest = output / "manifest.json"
    if manifest.exists():
        raise FileExistsError(f"{manifest} already exists; choose an empty output directory.")
    with tempfile.TemporaryDirectory(prefix="ltid-") as directory:
        temp = Path(directory)
        input_path = temp / "input.json"
        input_path.write_text(json.dumps(records), encoding="utf-8")
        script = Path(__file__).resolve().parent / "synthesize.ps1"
        subprocess.run(["pwsh", "-NoProfile", "-File", str(script), str(input_path), str(temp)], check=True)
        for record in records:
            name = record["id"]
            parts = []
            for suffix in ("opening", "question", "closing"):
                with wave.open(str(temp / f"{name}-{suffix}.wav"), "rb") as source:
                    if (source.getnchannels(), source.getsampwidth(), source.getframerate()) != (1, 2, 24000):
                        raise ValueError(f"Unexpected audio format for {name}-{suffix}")
                    parts.append(source.readframes(source.getnframes()))
            with wave.open(str(output / f"{name}.wav"), "wb") as target:
                target.setnchannels(2)
                target.setsampwidth(2)
                target.setframerate(24000)
                for channel, clip in ((1, parts[0]), (None, bytes(48000 * record["delay_seconds"])),
                                      (0, parts[1]), (None, bytes(48000)), (1, parts[2])):
                    stereo = bytearray(len(clip) * 2)
                    for offset in range(0, len(clip), 2):
                        if channel is not None:
                            stereo[offset * 2 + channel * 2:offset * 2 + channel * 2 + 2] = clip[offset:offset + 2]
                    target.writeframes(stereo)
    manifest.write_text(json.dumps(records, indent=2), encoding="utf-8")


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Generate fictional stereo WAV test recordings (Windows).")
    parser.add_argument("--output", type=Path, default=Path("generated"))
    generate(parser.parse_args().output)
