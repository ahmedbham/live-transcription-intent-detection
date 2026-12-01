import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from transcription_demo.setup_assets import upload_blobs


class Container:
    def __init__(self):
        self.names = []

    def create_container(self):
        pass

    def upload_blob(self, name, data, overwrite):
        self.names.append(name)
        if hasattr(data, "read"):
            self.audio = data.read()
        if name == "manifest.json":
            self.manifest = json.loads(data)


class SetupTests(unittest.TestCase):
    def test_manifest_is_published_after_audio_and_content(self):
        container = Container()
        class Service:
            def __init__(self, *_args, **_kwargs):
                pass

            def get_container_client(self, _):
                return container

        class Settings:
            storage_endpoint = "https://example.test"
            storage_container = "synthetic"

        records = [{"id": "test", "content": "synthetic"}]
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            (path / "test.wav").write_bytes(b"synthetic audio")
            with patch("transcription_demo.setup_assets.BlobServiceClient", Service):
                upload_blobs(Settings(), object(), path, records)
        self.assertEqual(container.names, ["audio/test.wav", "content/test.json", "manifest.json"])
        self.assertEqual(container.manifest, records)
