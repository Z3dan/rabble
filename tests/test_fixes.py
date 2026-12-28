"""Failure paths that need to interrupt a request at an exact point."""
import errno, os, subprocess, sys, tempfile, unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch


# Import without starting the server or looking at an existing data directory.
with tempfile.TemporaryDirectory() as data:
    mask = os.umask(0o077)
    try:
        with patch.object(sys, "argv", ["rabble.py", "--data", data]):
            import rabble as room
    finally:
        os.umask(mask)


class Fixes(unittest.TestCase):
    def setUp(self):
        self.data = Path(self.enterContext(tempfile.TemporaryDirectory()))
        chats, files = self.data / "chats", self.data / "files"
        chats.mkdir()
        files.mkdir()
        self.enterContext(patch.multiple(room, CHATS=chats, FILES=files, GONE=chats / "deleted", chats={}))
        self.launch = self.enterContext(patch.object(room, "launch"))

    def test_request_slots(self):
        with room.Server(("127.0.0.1", 0), room.Page, bind_and_activate=False) as server:
            with (patch.object(room.ThreadingHTTPServer, "process_request") as start,
                  patch.object(room.ThreadingHTTPServer, "process_request_thread", side_effect=OSError),
                  patch.object(server, "shutdown_request") as shut):
                for i in range(65):
                    server.process_request(i, None)
                self.assertEqual(start.call_count, 64)
                shut.assert_called_once_with(64)
                with self.assertRaises(OSError):
                    server.process_request_thread(0, None)
                start.side_effect = RuntimeError
                with self.assertRaises(RuntimeError):
                    server.process_request(65, None)
                start.side_effect = None
                server.process_request(66, None)
                start.assert_called_with(66, None)

    def test_request_sizes(self):
        for path, limit in [("/send", 43_000_000), ("/note", 3_000_000), ("/settings", 1_000_000)]:
            page = SimpleNamespace(path=path, known=lambda: True, reply=Mock(), rfile=Mock(),
                                   headers=Mock(**{"get_content_type.return_value": "application/json", "get.return_value": str(limit + 1)}))
            page.sent = lambda most: room.Page.sent(page, most)
            page.reply.return_value = None
            room.Page.post(page)
            page.reply.assert_called_once_with({"error": "This request is too large."}, code=413)
            page.rfile.read.assert_not_called()

    def test_logout_when_rewrite_fails(self):
        saved = self.data / "logins.json"
        page = SimpleNamespace(login_hashes_sent=lambda: (), reply=Mock())
        with patch.multiple(room, LOGINS=saved, tokens={"one": float("inf")}), patch.object(room, "write", side_effect=OSError):
            self.assertTrue(room.keep_logins())
            saved.write_text("{}")
            room.Page.log_out(page, True)
            self.assertFalse(room.tokens)
            self.assertFalse(saved.exists())
            self.assertIsNone(page.reply.call_args.args[0]["error"])
            saved.write_text("{}")
            with patch.object(Path, "unlink", side_effect=PermissionError):
                room.Page.log_out(page, True)
            self.assertTrue(saved.exists())
            self.assertIn("Old sessions may return after a restart", page.reply.call_args.args[0]["error"])

    def test_send_and_rename_when_write_fails(self):
        c = room.Chat("first", {"name": "Old"})
        with patch.object(room, "write", side_effect=OSError(errno.ENOSPC, "No space")):
            self.assertIn("Not sent", room.send(c, "hello", ["Claude"], [{"name": "hi.txt", "data": "aGk="}]))
            self.assertEqual(c.room["messages"], [])
            self.assertNotIn(c.id, room.chats)
            self.assertEqual(list((room.FILES / c.id).iterdir()), [])
            self.launch.assert_not_called()
            room.chats[c.id] = c
            self.assertIn("Not renamed", room.rename_chat(c, "New"))
            self.assertEqual(c.name(), "Old")
            c.say("Claude", "background reply")
            self.assertTrue(c.unsaved)
            self.assertEqual([m["who"] for m in c.room["messages"]], ["Claude", "Room"])

    def test_deleted_chat_is_not_recreated(self):
        c = room.chats["first"] = room.Chat("first")
        c.save(required=True)

        def unpack(files):
            self.assertIsNone(room.drop(c))
            return [("hi.txt", b"hi")]

        with patch.object(room, "unpack", side_effect=unpack):
            self.assertIn("gone", room.send(c, "hello", ["Claude"], existing=True))
        self.assertEqual(room.rename_chat(c, "New"), "This chat is gone.")
        page = SimpleNamespace(path="/send", known=lambda: True, sent=lambda most: {"chat": c.id}, reply=Mock())
        room.Page.post(page)
        self.assertEqual(page.reply.call_args.kwargs["code"], 409)
        self.assertFalse((room.CHATS / "first.json").exists())
        self.assertFalse((room.FILES / c.id).exists())
        self.launch.assert_not_called()
        self.assertIsNone(room.undrop(c.id))
        self.assertEqual(room.rename_chat(c, "Stale"), "This chat is gone.")

    def test_attachment_sync_failure_before_and_after_chat_replace(self):
        c = room.Chat("first")
        files = [{"name": "hi.txt", "data": "aGk="}]
        f = room.FILES / c.id / "hi.txt"
        with patch.object(room.notes, "sync_dir", side_effect=OSError(errno.EIO, "Could not sync")):
            self.assertIn("files were not saved", room.send(c, "hello", ["Claude"], files))
            self.assertFalse(f.exists())
            self.assertFalse((room.CHATS / "first.json").exists())

        def sync(folder):
            if folder == f.parent:
                self.assertEqual(flush.call_count, 1)  # file contents before their directory entry
            if folder == room.CHATS:
                self.assertEqual(flush.call_count, 2)  # then the chat JSON
                self.assertEqual(f.read_bytes(), b"hi")
                self.assertIn("hi.txt", (room.CHATS / "first.json").read_text())
                raise OSError(errno.EIO, "Could not sync")

        with (patch.object(room.notes, "sync_dir", side_effect=sync) as sync_dir,
              patch.object(os, "fsync", wraps=os.fsync) as flush):
            self.assertIn("could not be flushed", room.send(c, "hello", ["Claude"], files))
            self.assertEqual([call.args[0] for call in sync_dir.call_args_list], [f.parent, room.FILES, self.data, room.CHATS])
        self.assertTrue(f.exists())
        self.assertIs(room.chats[c.id], c)
        self.launch.assert_not_called()

    def test_note_syncs_before_acknowledging(self):
        folder = self.data / "notes" / "first"
        f = folder / "plan.md"

        def sync(folder):
            self.assertEqual(f.read_text(), "hello")
            self.assertTrue(flush.called)

        with (patch.object(room.notes, "sync_dir", side_effect=sync) as sync_dir,
              patch.object(os, "fsync", wraps=os.fsync) as flush):
            self.assertIsNone(room.notes.type_in(folder, f.name, "hello", None))
        flush.assert_called_once()
        self.assertEqual([call.args[0] for call in sync_dir.call_args_list], [folder, folder.parent])

    def test_sign_out_requires_confirmation(self):
        used, offers = {"Claude": {}}, {"Claude": {}}
        with (patch.multiple(room, used=used, offers=offers), patch.object(room, "login"), patch.object(room, "let_go"),
              patch.object(room, "tool_run") as run, patch.object(room, "status") as status,
              patch.object(room, "keep_used") as keep):
            for installed, state, code in [(True, None, 0), (True, False, 1), (False, False, 0), (True, True, 0)]:
                run.return_value = subprocess.CompletedProcess([], code, "", "")
                status.return_value = {"installed": installed, "in": state}
                self.assertTrue(room.sign_out("Claude"))
                self.assertIn("Claude", used)
                self.assertIn("Claude", offers)
            keep.assert_not_called()
            status.return_value = {"installed": True, "in": False}
            self.assertIsNone(room.sign_out("Claude"))
            self.assertFalse(used or offers)
            keep.assert_called_once()


if __name__ == "__main__":
    unittest.main()
