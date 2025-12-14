import os
import base64
import sqlite3
import markdown
from datetime import datetime

from flask import Flask, render_template, request, send_from_directory
from werkzeug.utils import secure_filename
from groq import Groq
from markupsafe import Markup

from reportlab.platypus import SimpleDocTemplate, Paragraph
from reportlab.lib.styles import getSampleStyleSheet

# ---------------- CONFIG ----------------
UPLOAD_FOLDER = "uploads"
ALLOWED_EXTENSIONS = {"png", "jpg", "jpeg", "dcm"}

app = Flask(__name__)
app.config["UPLOAD_FOLDER"] = UPLOAD_FOLDER
os.makedirs(UPLOAD_FOLDER, exist_ok=True)

# ---------------- DATABASE ----------------
def init_db():
    conn = sqlite3.connect("patients.db")
    c = conn.cursor()
    c.execute("""
        CREATE TABLE IF NOT EXISTS patient_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            patient_name TEXT,
            age TEXT,
            sex TEXT,
            doctor_name TEXT,
            modality TEXT,
            study_name TEXT,
            exam_date TEXT,
            language TEXT,
            image_path TEXT,
            report TEXT,
            created_at TEXT
        )
    """)
    conn.commit()
    conn.close()

# ---------------- HELPERS ----------------
def allowed_file(filename):
    return "." in filename and filename.rsplit(".", 1)[1].lower() in ALLOWED_EXTENSIONS

def encode_image(path):
    with open(path, "rb") as f:
        return base64.b64encode(f.read()).decode("utf-8")

# ---------------- PDF ----------------
def generate_pdf(report_text, patient, doctor):
    pdf_path = os.path.join(UPLOAD_FOLDER, "report.pdf")
    styles = getSampleStyleSheet()
    doc = SimpleDocTemplate(pdf_path)
    story = []

    story.append(Paragraph("<b>AI MEDICAL IMAGING REPORT (DRAFT)</b>", styles["Title"]))
    story.append(Paragraph("<br/>", styles["Normal"]))
    story.append(Paragraph(f"<b>Patient:</b> {patient}", styles["Normal"]))
    story.append(Paragraph(f"<b>Doctor:</b> {doctor}", styles["Normal"]))
    story.append(Paragraph("<br/>", styles["Normal"]))

    for line in report_text.split("\n"):
        story.append(Paragraph(line if line else "<br/>", styles["Normal"]))

    doc.build(story)
    return pdf_path

# ---------------- MEDICAL PROMPT ----------------
MEDICAL_QUERY = """
You are a senior radiologist.

Generate a PROFESSIONAL radiology report using markdown.

IMPORTANT RULES:
- This is a draft report only.
- Do NOT provide treatment or medication advice.
- Do NOT confirm diagnosis.

Include:
Findings
Severity
Impression
Advice
Disclaimer
"""

# ---------------- ROUTES ----------------
@app.route("/", methods=["GET", "POST"])
def index():
    result_html = None
    error = None
    pdf_ready = False

    if request.method == "POST":
        patient_name = request.form.get("patient_name")
        age = request.form.get("age")
        sex = request.form.get("sex")
        doctor_name = request.form.get("doctor_name")
        modality = request.form.get("modality")
        study_name = request.form.get("study_name")
        exam_date = request.form.get("exam_date")
        language = request.form.get("language")
        groq_api_key = request.form.get("groq_api_key")
        file = request.files.get("image")

        if not all([patient_name, doctor_name, groq_api_key, file]):
            error = "Please fill all required fields"
            return render_template("index.html", error=error)

        if not allowed_file(file.filename):
            error = "Invalid file type"
            return render_template("index.html", error=error)

        filename = secure_filename(file.filename)
        filepath = os.path.join(app.config["UPLOAD_FOLDER"], filename)
        file.save(filepath)

        try:
            img_b64 = encode_image(filepath)
            client = Groq(api_key=groq_api_key)

            prompt = f"""
Patient Details:
Patient Name: {patient_name}
Age: {age}
Sex: {sex}
Referring Doctor: {doctor_name}

Study Details:
Modality: {modality}
Study Name: {study_name}
Date of Examination: {exam_date}

Language: {language}

{MEDICAL_QUERY}
"""

            response = client.chat.completions.create(
                model="meta-llama/llama-4-scout-17b-16e-instruct",
                messages=[{
                    "role": "user",
                    "content": [
                        {"type": "text", "text": prompt},
                        {"type": "image_url", "image_url": {
                            "url": f"data:image/jpeg;base64,{img_b64}"
                        }}
                    ]
                }]
            )

            content = response.choices[0].message.content
            report_md = content[0]["text"] if isinstance(content, list) else content

            result_html = Markup(markdown.markdown(report_md))
            generate_pdf(report_md, patient_name, doctor_name)
            pdf_ready = True

            conn = sqlite3.connect("patients.db")
            c = conn.cursor()
            c.execute("""
                INSERT INTO patient_history
                (patient_name, age, sex, doctor_name, modality,
                 study_name, exam_date, language, image_path, report, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                patient_name, age, sex, doctor_name,
                modality, study_name, exam_date,
                language, filepath, report_md,
                datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            ))
            conn.commit()
            conn.close()

        except Exception as e:
            error = str(e)

    return render_template(
        "index.html",
        result_html=result_html,
        error=error,
        pdf_ready=pdf_ready
    )

@app.route("/history")
def history():
    conn = sqlite3.connect("patients.db")
    conn.row_factory = sqlite3.Row
    c = conn.cursor()
    c.execute("SELECT * FROM patient_history ORDER BY id DESC")
    rows = c.fetchall()
    conn.close()
    return render_template("history.html", rows=rows)

@app.route("/uploads/<path:filename>")
def download_file(filename):
    return send_from_directory("uploads", filename, as_attachment=True)

# ---------------- RUN (RENDER COMPATIBLE) ----------------
if __name__ == "__main__":
    init_db()
    app.run(host="0.0.0.0", port=10000)
