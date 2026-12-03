"""Manual load test: `locust -f loadtest/locustfile.py --host http://localhost:8787 -u 50 -r 5 -t 2m --headless`
Run the API against the mock LLM (LLM_BASE_URL_OVERRIDE) with RATE_*=0 DAILY_TURN_BUDGET=0 so no free-tier quota is spent."""
import random

from locust import HttpUser, between, task

FAQS = ["What happens if my payment fails?", "How do I change my billing email?", "What is your refund policy?"]
HERO = "I want to cancel my annual plan and get a refund. My email is pro@demo.test and my PIN is 2222."


class Customer(HttpUser):
    wait_time = between(1, 4)

    def on_start(self):
        j = self.client.post("/v1/sessions", name="create session").json()
        self.sid, self.h = j["session_id"], {"Authorization": f"Bearer {j['token']}"}

    def turn(self, msg, name):
        with self.client.post("/v1/chat/stream", json={"session_id": self.sid, "message": msg}, headers=self.h, stream=True,
                              name=name, catch_response=True) as r:
            body = r.text  # consume the whole SSE stream: latency = time to `done`
            if r.status_code != 200 or "event: done" not in body:
                r.failure(f"incomplete stream ({r.status_code})")

    @task(5)
    def faq(self):
        self.turn(random.choice(FAQS), "chat: FAQ (RAG)")

    @task(1)
    def refund_flow(self):
        self.turn(HERO, "chat: multi-step tool loop")

    @task(1)
    def history(self):
        self.client.get(f"/v1/sessions/{self.sid}/messages", headers=self.h, name="history")
