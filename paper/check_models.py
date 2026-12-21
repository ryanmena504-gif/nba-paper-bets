"""Logs whether each configured OpenRouter model id is listed and free.
Uses OpenRouter's public model list, so it needs no key."""
import json
import urllib.request

from . import config


def main() -> int:
    try:
        with urllib.request.urlopen("https://openrouter.ai/api/v1/models", timeout=60) as r:
            models = {m["id"]: m for m in json.loads(r.read()).get("data", [])}
    except Exception as e:
        print(f"::warning::Could not read OpenRouter's model list ({type(e).__name__})")
        return 0
    free = sorted(k for k, m in models.items() if k.endswith(":free"))
    print(f"Free models listed now ({len(free)}): {free}")
    for mid in config.NEWS_MODELS:
        m = models.get(mid)
        if not m:
            near = [k for k in models if k.split(":")[0].startswith(mid.split(":")[0].rsplit("-", 1)[0])][:5]
            print(f"::warning::{mid} is not listed on OpenRouter. Similar ids: {near}")
            continue
        p = m.get("pricing", {})
        free = str(p.get("prompt")) in ("0", "0.0") and str(p.get("completion")) in ("0", "0.0")
        print(f"{mid}: listed, free={free}, context={m.get('context_length')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
