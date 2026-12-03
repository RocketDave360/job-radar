\# Job Radar



I made this to help me find a job at 17. You put in a job type and your postcode, and it pulls nearby listings every hour and ranks them by how likely they are to take someone your age. It runs on your own computer and works anywhere in the UK, so use your own postcode.



\## What it does



\- Pulls jobs every hour from Reed, Jooble and any employer feeds you add

\- Scores them higher for apprenticeships, entry-level, no experience, school-leaver, part-time and weekend roles

\- Hides anything that says 18+, degree only, or wants loads of experience

\- Filters by radius, minimum hourly pay, how recently it was posted, part-time, remote, apprenticeships and no experience

\- Sorts by best match, pay, distance or newest

\- Shows which site each job link goes to, and has links to supermarket career pages

\- Lets you shortlist, mark as applied, or hide jobs



The suitability score is just keyword matching, so it will get things wrong. Always check the age requirement on the employer's actual advert before you apply.



\## Setup (Windows)



You need Python 3.10+ and Git.



```powershell

git clone \[https://github.com/RocketDave360/job-radar.git](https://github.com/RocketDave360/job-radar.git)

cd job-radar

python -m venv .venv

.venv\\Scripts\\activate

pip install -r requirements.txt

copy .env.example .env

```



Open `.env` and add your keys.



\- \*\*Reed (required):\*\* sign up at reed.co.uk/developers and put the key in `REED\_API\_KEY`

\- \*\*Jooble (optional):\*\* request one at uk.jooble.org/api/about and put it in `JOOBLE\_API\_KEY`

\- \*\*Employer feeds (optional):\*\* leave `EMPLOYER\_FEEDS` blank unless you've got the feed URLs



Use your own keys and don't commit `.env`. Git ignores it already.



\## Running it



```powershell

.venv\\Scripts\\activate

uvicorn app.main:app --host 127.0.0.1 --port 8787

```



Then go to http://localhost:8787.



Type a job title (like `retail`) and your postcode or town, set a radius, and hit \*\*Add search \& refresh\*\*. Once it's finished, jobs show up best match first. Each job has \*\*View job\*\*, \*\*Shortlist\*\*, \*\*Mark applied\*\* and \*\*Hide\*\* buttons. You can add more than one search, like a different job type or a second postcode.



It refreshes itself every hour, but only while the app is running. If your computer's off, nothing gets collected.



\## If something's not working



Go to http://localhost:8787/api/debug. It shows how many jobs each source returned and the last error for each one.



\- No Jooble jobs: check the key in `.env`, save it, and restart the app

\- Not many results: try a bigger radius or a simpler keyword



Everything's stored locally in the `data` folder.



Indeed and LinkedIn aren't included because their terms don't allow scraping. Their email job alerts are the way to go for those.

