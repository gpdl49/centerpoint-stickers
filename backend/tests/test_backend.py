import io
import json
import os
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, redirect_stdout
from unittest.mock import patch

from PIL import Image
from sticker_backend.app import create_app
from sticker_backend.images import MAX_UPLOAD_BYTES, InvalidImage, normalize
from sticker_backend.operator import main
from sticker_backend.store import connect, database_path
from werkzeug.test import EnvironBuilder


def picture(color="orange", size=(120, 70), format="PNG", **save_options):
    stream = io.BytesIO()
    Image.new("RGB", size, color).save(stream, format, **save_options)
    return stream.getvalue()


def animation(durations=(80, 120, 60), loop=2, size=(120, 70)):
    colors = ("red", "blue", "green")
    frames = [
        Image.new("RGBA", size, colors[index % len(colors)])
        for index in range(len(durations))
    ]
    stream = io.BytesIO()
    frames[0].save(
        stream, "WEBP", save_all=True, append_images=frames[1:],
        duration=list(durations), loop=loop,
    )
    return stream.getvalue()


class BackendTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, {
            "DATA_DIR": directory,
            "MATRIX_CANDIDATE_TOKEN": "test-collector-credential",
        }))
        self.app = create_app()
        self.app.testing = True
        self.client = self.app.test_client()

    def operator(self, *args):
        output = io.StringIO()
        with redirect_stdout(output), patch("sys.argv", ["operator", *args]):
            main()
        return output.getvalue()

    def issue(self, creator="artist", publisher="Local Artist"):
        return self.operator("issue-invite", creator, "--publisher", publisher).strip()

    def upload(self, *, token=None, data=None, route="/v1/submissions", client=None, **fields):
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        with closing(EnvironBuilder(
            path=route, method="POST", headers=headers,
            data={"file": (io.BytesIO(data if data is not None else picture()), "arbitrary.bin"), **fields},
        )) as request:
            environ = request.get_environ()
            with environ["wsgi.input"]:
                return (client or self.client).open(environ)

    def submit(self, token, **kwargs):
        fields = {"terms_accepted": "true", "rights_confirmed": "true"}
        fields.update(kwargs)
        return self.upload(token=token, **fields)

    def candidate(self, event_id, **kwargs):
        fields = {"token": "test-collector-credential", "event_id": event_id}
        fields.update(kwargs)
        return self.upload(route="/v1/internal/candidates", **fields)

    def catalog(self):
        return self.client.get("/v1/packs").json["packs"]

    def prepare(self, token):
        ids = []
        for color in ("orange", "blue", "red"):
            response = self.submit(token, data=picture(color))
            self.assertEqual(response.status_code, 202)
            sticker_id = response.json["id"]
            self.operator("approve", sticker_id)
            ids.append(sticker_id)
        return ids

    def publish(self, ids, name="Guest Pack"):
        self.operator(
            "publish", "--creator", "artist", "--name", name, "guest-pack",
            *(f"{sticker_id}=🙂" for sticker_id in ids),
        )

    def test_seed_catalog_media_and_local_filter(self):
        self.assertEqual(self.client.get("/healthz").json, {"status": "ok"})
        pack, = self.catalog()
        self.assertEqual(set(pack), {"id", "name", "publisher", "version", "animated", "tray_url", "stickers"})
        self.assertEqual((pack["publisher"], pack["version"], pack["animated"]), ("Centerpoint", "1", False))
        self.assertEqual(len(pack["stickers"]), 3)
        self.assertEqual(self.client.get("/v1/packs?blocked_publisher=Centerpoint").json, {"packs": []})
        self.assertEqual(self.catalog(), [pack])

        tray = self.client.get(pack["tray_url"])
        self.assertEqual(tray.mimetype, "image/png")
        self.assertEqual(Image.open(io.BytesIO(tray.data)).size, (96, 96))
        self.assertLessEqual(len(tray.data), 50 * 1024)
        for sticker in pack["stickers"]:
            self.assertEqual(set(sticker), {"id", "url", "emojis"})
            media = self.client.get(sticker["url"])
            self.assertEqual(media.mimetype, "image/webp")
            self.assertEqual(media.headers["Cache-Control"], "no-store")
            self.assertLessEqual(len(media.data), 100 * 1024)
            with Image.open(io.BytesIO(media.data)) as image:
                self.assertEqual(image.size, (512, 512))
                self.assertEqual(image.mode, "RGBA")
                self.assertEqual(image.getpixel((0, 0))[3], 0)

    def test_upload_validation_and_private_review(self):
        token = self.issue()
        self.assertEqual(self.submit(None).status_code, 401)
        self.assertEqual(self.submit("test-collector-credential").status_code, 401)
        self.assertEqual(self.submit(token, rights_confirmed="false").status_code, 400)
        self.assertEqual(self.upload(token=token, terms_accepted="true").status_code, 400)
        self.assertEqual(self.client.post(
            "/v1/submissions", json={}, headers={"Authorization": f"Bearer {token}"},
        ).status_code, 415)
        self.assertEqual(self.submit(token, data=b"not an image").status_code, 422)
        self.assertEqual(self.submit(token, data=b"x" * (MAX_UPLOAD_BYTES + 1)).status_code, 413)
        response = self.submit(token)
        submission_id = response.json["id"]
        self.assertEqual(response.json["status"], "pending")
        self.assertEqual(self.client.get(f"/media/signal-sprites/{submission_id}.webp").status_code, 404)
        self.assertEqual(json.loads(self.operator("review-list"))[0]["id"], submission_id)
        self.operator("reject", submission_id)
        self.assertEqual(json.loads(self.operator("review-list")), [])
        self.assertEqual(json.loads(self.operator("review-list", "--status", "rejected"))[0]["id"], submission_id)
        self.operator("revoke-invites", "artist")
        self.assertEqual(self.submit(token).status_code, 401)

    def test_matrix_auth_idempotency_concurrency_and_rights_review(self):
        invite = self.issue()
        self.assertEqual(self.candidate("fixture-event", token=invite).status_code, 401)
        self.assertEqual(self.candidate("").status_code, 400)
        self.assertEqual(self.candidate("fixture-event", data=b"text").status_code, 422)

        def send(_):
            return self.candidate("fixture-event", client=self.app.test_client())

        with ThreadPoolExecutor(max_workers=4) as pool:
            responses = list(pool.map(send, range(4)))
        self.assertEqual(sorted(response.status_code for response in responses), [200, 200, 200, 202])
        ids = {response.json["id"] for response in responses}
        submission_id, = ids
        self.assertEqual(sum(not response.json["duplicate"] for response in responses), 1)
        with connect(database_path()) as db:
            keys = [row["event_key"] for row in db.execute(
                "SELECT event_key FROM submissions WHERE source = 'matrix'"
            )]
        self.assertEqual(len(keys), 1)
        self.assertNotEqual(keys[0], "fixture-event")

        with self.assertRaises(SystemExit), patch("sys.stderr", new=io.StringIO()):
            self.operator("approve", submission_id)
        self.operator("approve", submission_id, "--rights-confirmed")
        self.client = create_app().test_client()
        self.assertEqual(self.candidate("fixture-event", data=b"changed").json, {
            "id": submission_id, "duplicate": True,
        })
        self.operator("ban-creator", "matrix")
        self.assertEqual(self.candidate("second-fixture-event").status_code, 403)
        self.assertEqual(self.candidate("fixture-event").status_code, 200)

    def test_matrix_is_optional(self):
        with patch.dict(os.environ, {"MATRIX_CANDIDATE_TOKEN": ""}):
            client = create_app().test_client()
        self.assertEqual(self.candidate("fixture-event", client=client).status_code, 503)

    def test_animated_intake_and_homogeneous_pack_publication(self):
        token = self.issue()
        animated = self.submit(token, data=animation())
        self.assertEqual(animated.status_code, 202)
        animated_id = animated.json["id"]
        self.operator("approve", animated_id)
        static_ids = self.prepare(token)
        with self.assertRaises(SystemExit), patch("sys.stderr", new=io.StringIO()) as error:
            self.publish([animated_id, *static_ids[:2]])
        self.assertIn("either static or animated", error.getvalue())

        ids = []
        for index in range(3):
            candidate = self.candidate(f"animated-fixture-{index}", data=animation(loop=index))
            self.assertEqual(candidate.status_code, 202)
            submission_id = candidate.json["id"]
            self.operator("approve", submission_id, "--rights-confirmed")
            ids.append(submission_id)
        self.operator(
            "publish", "--creator", "matrix", "--name", "Animated Group Pack", "animated-pack",
            *(f"{submission_id}=👋" for submission_id in ids),
        )
        pack = next(pack for pack in self.catalog() if pack["id"] == "animated-pack")
        self.assertTrue(pack["animated"])
        self.assertEqual([sticker["id"] for sticker in pack["stickers"]], ids)

        tray = self.client.get(pack["tray_url"])
        with Image.open(io.BytesIO(tray.data)) as image:
            self.assertEqual(image.size, (96, 96))
            self.assertFalse(image.is_animated)
            red, green, blue, alpha = image.convert("RGBA").getpixel((48, 48))
            self.assertGreater(red, max(green, blue))
            self.assertEqual(alpha, 255)
        self.assertLessEqual(len(tray.data), 50 * 1024)

        sticker = self.client.get(pack["stickers"][0]["url"])
        self.assertEqual(sticker.mimetype, "image/webp")
        with Image.open(io.BytesIO(sticker.data)) as image:
            self.assertTrue(image.is_animated)
            self.assertEqual(image.n_frames, 3)

    def test_existing_database_migrates_static_submissions(self):
        with connect(database_path(), write=True) as db:
            db.execute("ALTER TABLE submissions DROP COLUMN animated")
        self.client = create_app().test_client()
        pack, = self.catalog()
        self.assertFalse(pack["animated"])
        self.assertEqual(pack["id"], "signal-sprites")
        self.assertEqual(self.submit(self.issue(), data=animation()).status_code, 202)

    def test_publish_update_report_takedown_and_ban(self):
        token = self.issue()
        ids = self.prepare(token)
        with self.assertRaises(SystemExit), patch("sys.stderr", new=io.StringIO()):
            self.publish(ids[:2])
        self.publish(ids)
        pack = next(pack for pack in self.catalog() if pack["id"] == "guest-pack")
        self.assertEqual(pack["publisher"], "Local Artist")
        self.assertEqual(pack["version"], "1")
        self.assertEqual([sticker["id"] for sticker in pack["stickers"]], ids)
        replaced = self.submit(token).json["id"]
        self.operator("approve", replaced)
        self.publish([*ids[1:], replaced], "Revised Pack")
        updated = next(pack for pack in self.catalog() if pack["id"] == "guest-pack")
        self.assertEqual((updated["version"], updated["name"]), ("2", "Revised Pack"))
        self.assertEqual(self.client.get(pack["stickers"][0]["url"]).status_code, 404)

        report = {"pack_id": "guest-pack", "reason": "Review requested"}
        for _ in range(2):
            self.assertEqual(self.client.post("/v1/reports", json=report).status_code, 202)
        self.assertEqual(self.client.post("/v1/reports", json={**report, "reason": ""}).status_code, 400)
        self.assertEqual(self.client.post("/v1/reports", json={**report, "reason": "x" * 9000}).status_code, 413)
        self.assertEqual(self.client.post("/v1/reports", json={**report, "pack_id": "unknown"}).status_code, 404)
        self.assertEqual(len(json.loads(self.operator("reports"))), 1)
        self.operator("takedown", "guest-pack")

        self.operator(
            "publish", "--creator", "artist", "--name", "Second Pack", "second-pack",
            *(f"{sticker_id}=🙂" for sticker_id in ids),
        )
        second_pack = next(pack for pack in self.catalog() if pack["id"] == "second-pack")
        self.assertEqual(self.client.get(second_pack["tray_url"]).status_code, 200)
        self.operator("ban-creator", "artist")
        self.assertEqual(self.submit(token).status_code, 401)
        self.client = create_app().test_client()
        self.assertEqual([pack["id"] for pack in self.catalog()], ["signal-sprites"])
        for removed in (updated, second_pack):
            self.assertEqual(self.client.get(removed["tray_url"]).status_code, 404)
            self.assertEqual(self.client.get(removed["stickers"][0]["url"]).status_code, 404)
        with self.assertRaises(SystemExit), patch("sys.stderr", new=io.StringIO()):
            self.issue()


class ImageTests(unittest.TestCase):
    def test_exif_rotation_and_metadata_removal(self):
        exif = Image.Exif()
        exif[274] = 6
        exif[270] = "discard this metadata"
        jpeg = picture(size=(120, 70), format="JPEG", exif=exif)
        with Image.open(io.BytesIO(normalize(jpeg).data)) as image:
            x1, y1, x2, y2 = image.getbbox()
            self.assertGreater(y2 - y1, x2 - x1)
            self.assertFalse(image.getexif())

    def test_animated_png_and_oversized_rasters_rejected(self):
        animated = picture(
            format="PNG", save_all=True, duration=100,
            append_images=[Image.new("RGB", (120, 70), "green")],
        )
        with self.assertRaisesRegex(InvalidImage, "Use WebP"):
            normalize(animated)
        with self.assertRaisesRegex(InvalidImage, "megapixels"):
            normalize(picture(size=(4001, 4000)))
        with Image.open(io.BytesIO(normalize(picture(size=(1, 8192))).data)) as image:
            self.assertEqual(image.size, (512, 512))

    def test_animation_preserves_frames_durations_alpha_and_loop(self):
        sticker = normalize(animation())
        self.assertTrue(sticker.animated)
        self.assertLessEqual(len(sticker.data), 500 * 1024)
        with Image.open(io.BytesIO(sticker.data)) as image:
            self.assertEqual(image.size, (512, 512))
            self.assertEqual(image.info["loop"], 2)
            self.assertEqual(image.n_frames, 3)
            durations = []
            for index in range(image.n_frames):
                image.seek(index)
                image.load()
                durations.append(image.info["duration"])
                self.assertEqual(image.convert("RGBA").getpixel((0, 0))[3], 0)
            self.assertEqual(durations, [80, 120, 60])

    def test_animation_rejects_out_of_range_duration_and_frame_count(self):
        with self.assertRaisesRegex(InvalidImage, "at least 8 ms"):
            normalize(animation(durations=(7, 80)))
        with self.assertRaisesRegex(InvalidImage, "10 seconds"):
            normalize(animation(durations=(5000, 5001)))
        with self.assertRaisesRegex(InvalidImage, "frame or decoded pixel limit"):
            normalize(animation(durations=(20,) * 121, size=(12, 12)))


if __name__ == "__main__":
    unittest.main()
