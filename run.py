"""Start the two Python APIs, the TypeScript inbox and the web console."""
from __future__ import annotations

import argparse
import subprocess
import sys
import time
from pathlib import Path
from urllib.request import urlopen

from common.settings import environment

ROOT = Path(__file__).resolve().parent


def main() -> None:
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--offline", action="store_true", help="Use deterministic local behavior.")
    mode.add_argument("--ollama", action="store_true", help="Use the installed local Ollama model.")
    parser.add_argument("--crawl", action="store_true", help="Start the first crawl in the background.")
    parser.add_argument("--vision-only", type=int, metavar="COUNT", help="Describe up to COUNT indexed screenshots.")
    parser.add_argument("--image-article", help="Optional article ID to use for the vision-only job.")
    args = parser.parse_args()
    env = environment(ROOT)
    if args.offline:
        env["ANTHROPIC_API_KEY"] = ""
        env["AI_PROVIDER"] = "offline"
        env["ENABLE_DAILY_CRAWL"] = "0"
        env["CRAWL_ON_START"] = "0"
    if args.ollama:
        env["AI_PROVIDER"] = "ollama"
    if args.crawl:
        env["CRAWL_ON_START"] = "1"
    if args.vision_only is not None:
        if args.vision_only < 1:
            parser.error("--vision-only needs a positive count.")
        command = [sys.executable, "-m", "task1_knowledge.crawler", "--vision-only",
                   "--vision-limit", str(args.vision_only)]
        if args.image_article:
            command.extend(("--article-id", args.image_article))
        raise SystemExit(subprocess.call(command, cwd=ROOT, env=env))
    children: list[subprocess.Popen[bytes]] = []
    base_url = f"http://127.0.0.1:{env.get('UI_PORT', '8000')}"
    try:
        for cmd in ([sys.executable, "-m", "task1_knowledge.app"],
                    [sys.executable, "-m", "task3_scope.app"],
                    ["node", "--disable-warning=ExperimentalWarning", "task2_inbox/server.ts"]):
            children.append(subprocess.Popen(cmd, cwd=ROOT, env=env))
        health_urls = [f"{base_url}/health",
                       f"http://127.0.0.1:{env.get('KNOWLEDGE_PORT', '8001')}/health",
                       f"http://127.0.0.1:{env.get('SCOPE_PORT', '8003')}/health"]
        for url in health_urls:
            for _ in range(100):
                if any(child.poll() is not None for child in children):
                    raise RuntimeError("A service exited before startup.")
                try:
                    with urlopen(url, timeout=1):
                        break
                except OSError:
                    time.sleep(0.1)
            else:
                raise RuntimeError(f"Service did not start: {url}")
        print(f"AI Tech Consultant ready at {base_url}", flush=True)
        while all(child.poll() is None for child in children):
            time.sleep(0.5)
        raise RuntimeError("A service stopped.")
    except KeyboardInterrupt:
        pass
    finally:
        for child in children:
            if child.poll() is None:
                child.terminate()
        for child in children:
            try:
                child.wait(timeout=3)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()


if __name__ == "__main__":
    main()
