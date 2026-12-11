from flask import Flask, render_template, request

from wiki import race, url_to_title

app = Flask(__name__)


@app.route("/", methods=["GET", "POST"])
def main():
    if request.method == "GET":
        return render_template("index.html", steps=[], message="", error=False, start="", end="")

    start = (request.form.get("start") or "").strip()
    end = (request.form.get("end") or "").strip()

    if not start or not end:
        return render_template("index.html", steps=[], message="Enter both a start and a target article.",
                               error=True, start=start, end=end)

    path, message = race(start, end)
    steps = [{"title": url_to_title(url), "url": url} for url in path]

    return render_template("index.html", steps=steps, message=message, error=not path,
                           start=start, end=end)


if __name__ == "__main__":
    app.run(debug=True)
