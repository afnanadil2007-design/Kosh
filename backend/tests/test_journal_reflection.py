"""Reflection uses only deliberately selected, current entries in the active book."""

from fastapi.testclient import TestClient
from kosh.main import create_app


def test_reflection_scope_revision_and_deletion(tmp_path):
    headers = {"X-Kosh-Local": "1"}
    base = "/api/companion/journal"
    with TestClient(create_app(tmp_path / "sample")) as book:

        def create(title, text):
            state = book.post(base, json={"title": title, "text": text}, headers=headers).json()
            return next(entry for entry in state["journal"] if entry["title"] == title)

        first = create("Earlier", "I wanted more evidence before deciding.")
        second = create("Today", "I compared the reported dates.")
        create("Unselected", "Do not retrieve this synthetic note.")
        endpoint = f"{base}/{second['id']}/reflection"
        scope = {"expected_revision": 0}

        def reflect():
            return book.post(endpoint, json=scope, headers=headers)

        reply = reflect()
        assert reply.status_code == 200, reply.text
        assert reply.json()["mode"] == "local_prompt"
        assert [item["id"] for item in reply.json()["sources"]] == [second["id"]]
        assert (
            book.post(
                f"{base}/{first['id']}/reflection",
                json={**scope, "related": {"id": second["id"], "revision": 0}},
                headers=headers,
            ).status_code
            == 422
        )
        scope["related"] = {"id": first["id"], "revision": 0}
        result = reflect().json()
        assert [item["quote"] for item in result["sources"]] == [second["text"], first["text"]]
        assert "Unselected" not in str(result)
        with TestClient(create_app(tmp_path / "another")) as other:
            assert other.post(endpoint, json=scope, headers=headers).status_code == 422
        edit = book.post(
            f"{base}/{first['id']}/edit",
            json={"expected_revision": 0, "text": "Changed evidence."},
            headers=headers,
        )
        assert edit.status_code == 200
        assert reflect().status_code == 422
        scope["related"]["revision"] = 1
        assert reflect().status_code == 200
        book.post(f"{base}/{first['id']}/delete", json={"expected_revision": 1}, headers=headers)
        assert reflect().status_code == 422
        del scope["related"]
        assert reflect().status_code == 200
