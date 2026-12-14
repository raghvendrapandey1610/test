# Hello — classroom MCQ test platform

## What this project does

- Students join with their name, roll number, and the exam code from their teacher.
- Multiple-choice answers save automatically; the server enforces the test deadline.
- Students see a live score and rank. Correct answers stay hidden until submission.
- Teachers can create exams, add multiple questions per exam, view the full question list with correct answers, see who joined/submitted, and review each student's responses.
- Teacher views refresh every 5 seconds; student totals on the dashboard refresh every 10 seconds.
- Fullscreen and tab visibility events are logged and shown to the teacher.

## Project structure

```text
Hello/
├── app.py
├── requirements.txt
├── README.md
├── .env.example
├── .gitignore
├── templates/
│   ├── admin.html
│   ├── admin_login.html
│   ├── attempt.html
│   ├── base.html
│   ├── home.html
│   ├── report.html
│   ├── review.html
│   └── test.html
└── static/
    └── style.css
```

`hello.db` is created automatically the first time the app starts. It stores exams, questions, attempts, answers, and activity logs on this computer.

## Start the app on Windows

1. Open this `Hello` folder in VS Code.
2. Select **Terminal → New Terminal**.
3. Check that Python is installed:

   ```powershell
   python --version
   ```

   If it is not recognized, install Python from [python.org](https://www.python.org/downloads/), select **Add python.exe to PATH**, and restart VS Code.
4. Create and activate a virtual environment:

   ```powershell
   python -m venv venv
   .\venv\Scripts\Activate.ps1
   ```

   If PowerShell blocks activation, run this in the same terminal and try again:

   ```powershell
   Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
   .\venv\Scripts\Activate.ps1
   ```
5. Install the app dependency and start the server:

   ```powershell
   pip install -r requirements.txt
   python app.py
   ```
6. On the computer running the app, open `http://127.0.0.1:5006` in Chrome.

Leave that terminal open while the test is running. Stop the app with **Ctrl+C**.

## Let classmates connect over the same Wi-Fi

The app listens on the computer's network interfaces so other devices on the same local network can connect. On the teacher's computer, run `ipconfig` and find its **IPv4 Address**. Students on the same trusted Wi-Fi can then open `http://TEACHER-IP:5006` (replace `TEACHER-IP` with that address). If Windows Firewall asks, allow Python on **Private networks only**.

This is not public website hosting. Do not expose this development server to the internet. Real classroom deployment needs school approval, HTTPS, a production server, secure secrets, backups, and a privacy notice. The teacher login page includes a **Remember me** option for a 14-day session.

Change the teacher password and secret key before using real student data. Set these environment variables in PowerShell before starting the server:

```powershell
$env:ADMIN_USER = "your-teacher-name"
$env:ADMIN_PASSWORD = "use-a-long-unique-password"
$env:SECRET_KEY = "use-a-long-random-secret"
python app.py
```

`.env.example` is a reference only; the app does not load a `.env` file automatically.

## Create an exam

1. Sign in at `/admin/login`.
2. Use **Create an exam** to set a title, unique code, and duration.
3. Add questions and choose the correct option.
4. Share the exam code and server URL with students.
5. Open **Open report** to monitor the live ranking and see which students answered each question incorrectly. Use **Delete test** on the admin dashboard to remove a test and its student results.

## Fullscreen and privacy notes

Browsers require a user gesture to enter fullscreen. Students click **Enter fullscreen & start** to begin the test; the timer starts after fullscreen opens. Exiting fullscreen automatically submits the test after saving answers. The app records fullscreen changes and tab visibility changes as limited browser signals; these are not proof of cheating and should not be used alone for disciplinary decisions. Tell students what is recorded and follow your school's privacy rules.
