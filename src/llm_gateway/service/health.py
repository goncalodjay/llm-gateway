import http.client
import json
import time

ANSWER_SECONDS = 2


def gateway_responds(port: int) -> bool:
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=ANSWER_SECONDS)
    try:
        connection.request("GET", "/healthz")
        answer = json.loads(connection.getresponse().read(4096))
        return isinstance(answer, dict) and answer.get("status") == "ok" and "version" in answer
    except (OSError, http.client.HTTPException, ValueError):
        return False
    finally:
        connection.close()


def wait_until_it_responds(port: int, seconds: float) -> bool:
    deadline = time.monotonic() + seconds
    while not gateway_responds(port):
        if time.monotonic() > deadline:
            return False
        time.sleep(0.1)
    return True
