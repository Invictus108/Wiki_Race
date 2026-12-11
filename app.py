import threading
import time
import uuid

from flask import Flask, jsonify, render_template, request

from wiki import race, url_to_title

app = Flask(__name__)

# Races run in background threads so long searches never hit an HTTP timeout
# (browser, Flask dev server, or gunicorn's 30s worker timeout). The page
# polls /api/race/<id> for progress and the final result.
JOBS = {}
JOBS_LOCK = threading.Lock()
JOB_TTL = 30 * 60  # forget finished jobs after 30 minutes


def run_job(job_id, start, end):
    job = JOBS[job_id]

    def progress(info):
        job["progress"] = info

    try:
        path, message, all_paths = race(start, end, progress=progress)
        job["result"] = {
            "ok": bool(path),
            "message": message,
            "steps": [{"title": url_to_title(url), "url": url} for url in path],
            "paths": [[{"title": url_to_title(url), "url": url} for url in p] for p in all_paths],
        }
    except Exception as e:  # never leave the page polling forever
        print(f"Race failed: {e!r}")
        job["result"] = {"ok": False, "message": "Something went wrong talking to Wikipedia. Please try again.", "steps": [], "paths": []}
    job["done"] = True
    job["finished_at"] = time.time()


def cleanup_jobs():
    now = time.time()
    with JOBS_LOCK:
        for job_id in [j for j, job in JOBS.items() if job["done"] and now - job["finished_at"] > JOB_TTL]:
            del JOBS[job_id]


@app.route("/")
def main():
    return render_template("index.html")


@app.route("/api/race", methods=["POST"])
def start_race():
    data = request.get_json(silent=True) or request.form
    start = (data.get("start") or "").strip()
    end = (data.get("end") or "").strip()
    if not start or not end:
        return jsonify({"error": "Enter both a start and a target article."}), 400

    cleanup_jobs()
    job_id = uuid.uuid4().hex
    with JOBS_LOCK:
        JOBS[job_id] = {"done": False, "progress": {"status": "Starting"}, "result": None, "finished_at": None}
    threading.Thread(target=run_job, args=(job_id, start, end), daemon=True).start()
    return jsonify({"id": job_id})


@app.route("/api/race/<job_id>")
def race_status(job_id):
    job = JOBS.get(job_id)
    if job is None:
        return jsonify({"error": "Race not found. Please start a new one."}), 404
    return jsonify({"done": job["done"], "progress": job["progress"], "result": job["result"]})


if __name__ == "__main__":
    app.run(debug=True, threaded=True)
