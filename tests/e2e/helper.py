"""Helpers for the browser test of the capture app.

  helper.py photo OUT.jpg W H   write a test photo
  helper.py read                run the worker once over everything waiting, with
                                Claude replaced by a canned answer (no network)
"""
import json
import sys


def photo(out: str, width: int, height: int) -> None:
    from PIL import Image, ImageDraw
    im = Image.new("RGB", (width, height), (250, 246, 235))
    d = ImageDraw.Draw(im)
    for y in range(200, height - 100, 160):
        d.rectangle((150, y, width - 150, y + 24), fill=(60, 60, 70))
    im.save(out, quality=90)


ANSWER = {
    "title": "Oat biscuits", "description": "", "yield_amount": {"n": 24, "d": 1}, "yield_label": "biscuits",
    "prep_minutes": None, "cook_minutes": None,
    "groups": [{"name": "", "ingredients": [
        {"quantity": {"min": {"n": 1, "d": 2}, "max": None}, "unit": "cup", "item": "butter", "note": "", "scales": True}]}],
    "steps": ["Cream the butter.", "Bake at 180 C for 1[?] minutes."],
    "notes": "", "source": "", "tags": [],
}


def read() -> None:
    from wiki import worker
    from wiki.db import connect, migrate
    from wiki.extract import claude

    def fake(client, model, photos, text):
        return claude.Reply(text=json.dumps(ANSWER), model=model, input_tokens=3000,
                            output_tokens=500, stop_reason="end_turn")
    claude.read_recipe = fake
    claude.make_client = lambda key: None
    con = connect()
    migrate(con)
    while worker.run_once(con):
        pass


if __name__ == "__main__":
    if sys.argv[1] == "photo":
        photo(sys.argv[2], int(sys.argv[3]), int(sys.argv[4]))
    else:
        read()
