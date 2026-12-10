"""Opt-in real inference check against a running local app, with synthetic facts."""
import argparse
import json
from pathlib import Path
import time
import uuid

import httpx


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--url",default="http://127.0.0.1:8000")
    parser.add_argument("--output",default="data/live-smoke.json")
    args = parser.parse_args()
    report = {"synthetic_data":True,"cases":[]}
    with httpx.Client(base_url=args.url,timeout=30,trust_env=False) as client:
        boot = client.get("/api/bootstrap").raise_for_status().json()
        client.headers["X-CSRF-Token"] = boot["csrf"]
        report["model"] = boot["model"]
        assert boot["model"]["ready"] and boot["mode"] == "llama", "Start the local model first"
        cid = client.post("/api/chats").raise_for_status().json()["id"]

        def send(text,news_id=None):
            started = time.monotonic()
            body = {"content":text,"request_id":uuid.uuid4().hex,"news_id":news_id}
            mid = client.post(f"/api/chats/{cid}/messages",json=body).raise_for_status().json()["id"]
            while time.monotonic()-started < 400:
                result = client.get(f"/api/chats/{cid}").raise_for_status().json()
                row = next(m for m in result["messages"] if m["id"] == mid)
                if row["status"] == "error":
                    raise RuntimeError(row["meta"]["error"])
                if row["status"] == "done":
                    answer = next(m for m in result["messages"] if m["id"] > mid and m["role"] == "assistant")
                    case = {"user":text,"answer":answer["content"],"seconds":round(time.monotonic()-started,2),"meta":answer["meta"]}
                    report["cases"].append(case)
                    print(json.dumps(case,ensure_ascii=False),flush=True)
                    return answer
                time.sleep(2)
            raise TimeoutError("Live inference exceeded 400 seconds")

        send("Меня зовут Саша. Я живу в Казани. Я люблю фотографию. Сегодня мне немного грустно — тяжёлый день.")
        state = client.get("/api/state").json()
        assert len(state["memories"]) == 3
        client.post("/api/life/advance").raise_for_status()
        cid = client.post("/api/chats").raise_for_status().json()["id"]
        answer = send("Помнишь, как меня зовут и что я люблю? И как идут дела у Льва с вашей выставкой?")
        assert "Саша" in answer["content"] and "фотографию" in answer["content"]
        assert answer["meta"]["trace"]["retrieved_memory_ids"]
        assert "exhibition-1" in answer["meta"]["trace"]["story_ids"]
        client.post(f"/api/messages/{answer['id']}/feedback",json={"action":"shorter"}).raise_for_status()
        answer = send("Расскажи немного про Элину.")
        assert answer["meta"]["trace"]["style"]["detail"] == .35
        rss = client.post("/api/news/refresh").raise_for_status().json()
        report["news_status"] = rss["status"]
        item = next((n for n in rss["items"] if "exercise" in n["title"].lower()),rss["items"][0])
        answer = send("Давай обсудим эту новость. Что из неё известно, а что пока нельзя утверждать?",item["id"])
        assert answer["meta"]["sources"] and answer["meta"]["sources"][0]["id"] == item["id"]
        report["final_state"] = client.get("/api/state").json()["state"]
        output = Path(args.output)
        output.parent.mkdir(parents=True,exist_ok=True)
        output.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf-8")
        print("Saved " + str(output),flush=True)


if __name__ == "__main__":
    main()
