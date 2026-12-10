# Stanner

CS 452 Final Project

## Project Summary

Stanner is designed to help fans keep up to date on everything their favorite artists are doing. Everything from concerts to new releases is covered and automatically updated so that fans can follow their artists. Designed by a stan - stalker fan - for stanners.

---

## Live Demo

**https://stanner-523j.onrender.com/**

The landing page has interactive demos with sample data, so you can try it without an account. The site runs on a free server that sleeps when idle, so the first visit can take about a minute to load. Usually it takes only 10 seconds or so to load.

---

## Diagrams

### Current architecture

```mermaid
flowchart LR
    user["Browser"]

    subgraph render["Render (free web service)"]
        web["Flask app on gunicorn<br/>accounts, dashboard, JSON API"]
    end

    subgraph neon["Neon"]
        db[("Postgres")]
    end

    subgraph actions["GitHub Actions"]
        hourly["Hourly: YouTube"]
        daily["Daily: MusicBrainz, setlist.fm,<br/>JamBase, Wikimedia"]
        weekly["Weekly: YouTube 30-day refresh"]
    end

    sources["Outside APIs<br/>MusicBrainz, YouTube, setlist.fm,<br/>JamBase, Wikidata"]
    health["healthchecks.io"]

    user -->|HTTPS| web
    web <-->|read and write| db
    web -->|artist search| sources
    sources --> hourly & daily & weekly
    hourly & daily & weekly -->|insert and update| db
    actions -.->|status pings| health
    user -.->|images and map tiles| media["Cover Art Archive, YouTube,<br/>Wikimedia, OpenStreetMap"]
```

### Data model

```mermaid
erDiagram
    users ||--o{ user_follows : follows
    users ||--o{ user_groups : owns
    artists ||--o{ user_follows : "is followed in"
    user_groups ||--o{ group_members : contains
    user_follows ||--o{ group_members : "is placed in"
    artists ||--o{ events : has
    artists ||--o{ artist_links : "parent or child of"
    artists ||--o| commons_photos : "pictured by"

    users {
        bigint id PK
        text email
        text password_hash
        float home_lat
        float home_lon
    }
    artists {
        text id PK "MusicBrainz ID"
        text name
        text kind
        text youtube_channel_id
        text_array genres
    }
    events {
        text source PK
        text source_id PK
        text artist_id
        text type "release, video, announcement, concert"
        timestamptz event_time
        jsonb payload
    }
    user_follows {
        bigint user_id PK
        text mbid PK
    }
    user_groups {
        bigint id PK
        bigint user_id FK
        text name
    }
    group_members {
        bigint group_id PK
        text mbid PK
    }
    artist_links {
        text parent_id
        text child_id
        text relation
    }
    commons_photos {
        text artist_id PK
        text url
        text license
    }
```

### Future plan: AWS

Not built yet. The goal is one server running the same Docker setup used in development, managed with Terraform.

```mermaid
flowchart LR
    user["Browser"]

    subgraph aws["AWS (us-east-2)"]
        cdn["CloudFront<br/>HTTPS"]
        cognito["Cognito<br/>login"]
        subgraph ec2["One EC2 t4g.small, Docker Compose"]
            app["Web app"]
            timers["systemd timers<br/>hourly, daily, weekly ingest"]
            pg[("Postgres<br/>on its own EBS volume")]
        end
        ssm["SSM Parameter Store<br/>secrets"]
        s3[("S3<br/>nightly backups")]
        budget["Budget alarm"]
    end

    sources["Outside APIs"]
    health["healthchecks.io"]

    user --> cdn --> app
    user -->|sign in| cognito
    app <--> pg
    sources --> timers --> pg
    ssm -.-> ec2
    pg -->|pg_dump| s3
    timers -.-> health
```

---

## What I Learned

- Data scraping, normalization, and presentation. The site draws a lot of different information from a lot of different places automatically, so learning to make sure the right information is being ingested, properly processed, and displayed in an interesting and useful way was my greatest takeaway.
- UI / UX design with AI. My workflow was to build the backend, create the features I want, and then fix the Frontend UI /UX design. This ended up turning out really well, and using claude design was a big help. Using the in console claude in vs code didn't give nearly as good of output for UI / UX design. A more overall idea: AI isn't very creative. The design or creative aspect of it is entirely up to me. Claude can only build my ideas, not create ideas.
- Playing nice with other services and API's. Jumping through hoops to comply with services is difficult at a free, non commercial tier. Taking it to a commercial tier will be difficult
- Postgres vs BigQuery. The project switched from BigQuery to Postgress as the users sections was built. The bigger takeaway is that different tools have different strengths and weaknesses, and choosing the right data model early on makes life a lot easier.

---

## Does It Integrate with AI?

No. Stanner has no AI features at runtime. For example, it sorts YouTube videos into releases, announcements and other videos with plain keyword rules, not a model.

An AI assistant for asking about concerts and upcoming releases is one of my [future ideas](futureIdeas.md).

---

## How I Used AI to Build It

I built Stanner with Claude Code, Anthropic's coding agent.

- **Planning:** turning my initial design into a phased roadmap, and weighing hosting and database options.
- **Building:** writing the data fetchers, the move from BigQuery to Postgres, accounts, and the front end.
- **Testing:** following test-driven development, where a failing test is written before each feature or fix.
- **Debugging and deploying:** fixing ingest and map errors, and putting the site online with Render, Neon and GitHub Actions.
- **Guardrails:** I wrote project rules in [`AGENTS.md`](AGENTS.md) that the AI had to follow, covering testing, security, data source terms and asking before creating cloud resources.

---

## Why This Project Is Interesting to Me

I am a fan - stan - of a lot of different artists across different genres and it takes a lot of time to follow all of my artists. It gets even worse when individual members of groups do solo activities. I wanted an easy way to keep up with everything that is going on across the artists I like. The second part that interests me is the concert side of the app. Going to concerts is my #1 hobby - in terms of money if not in terms of time - and I want to know when I can go to any concert I can. I said this app is free but that is a lie because it has already influenced me into buying 400$ worth of concert tickets for next year. 

---

## Failover, Scaling, Performance, Authentication and Concurrency

### Failover

- One failing artist or data source doesn't stop the rest of an ingest run.
- API calls retry with increasing delays on rate limits and server errors, and a source gives up after 5 failures in a row.
- Each run is recorded as `ok`, `partial` or `error`. Only `ok` runs move the "fetched up to here" marker, so the next run picks up anything that was missed. This is only reported to admin accounts - mine.
- The website reads only from the database (apart from artist search), so it keeps working when a data source is down.
- healthchecks.io receives a ping from each scheduled job. If a job fails I get an email.
- **Limit:** there is one web server and one database, with no standby. The AWS plan adds nightly backups but is still a single server.

### Scaling

- Each artist is stored once and shared by everyone who follows them, so ingest cost grows with the number of different artists, not the number of users.
- The first limits are the free API quotas: YouTube covers about 400 channels checked hourly, and JamBase about 200 artists checked weekly. Accounts are capped at 50 follows. Data ingest is the greatest scaling problem, especially for a commercial level.
- The web app runs as one process with 16 threads. Its cache and login attempt counter live in memory, so they would need to move to a shared store before adding more servers.

### Performance

- Indexes on events by artist and type, and by date.
- The artist graph, the most expensive thing to build, is cached for 10 minutes.
- Feeds load 50 events at a time, and images load only as they're needed.
- Ingest bulk loads rows with Postgres `COPY`.
- Images are linked from their sources instead of stored.
- **Limit:** each query opens a new database connection; connection pooling would be the next improvement.

### Authentication

- Email and password accounts, with passwords stored only as salted hashes.
- Every route that serves user or pipeline data requires login, and each user sees only their own follows and groups.
- Every form that changes data checks a CSRF token.
- 5 failed logins lock that email and address pair out for 15 minutes.
- Changing your password logs out your other devices.
- All SQL input is parameterized, and the admin page appears as "not found" to everyone else.

### Concurrency

- The three scheduled jobs share one GitHub Actions concurrency group, so two never write at the same time.
- `(source, source_id)` is the primary key and inserts use `ON CONFLICT`, so running a fetch twice creates no duplicates.
- Multi-step writes run in transactions, and the artist refresh locks the follows table so a follow made mid-refresh isn't lost.
- A rate limiter keeps requests within each API's limits, such as one per second for MusicBrainz.

---

## More Documentation

- [`current_design.md`](current_design.md): setup, running locally, hosting, data sources and design notes
- [`ROADMAP.md`](ROADMAP.md): plan and status
- [`futureIdeas.md`](futureIdeas.md): ideas for later

---

## Time Log

| Date | What | Hours |
|------|------|-------|
| 11/17/2026 | Created repo and project log | 0.5 |
| 11/30/2026 | Data scraping and legal terms review; moved to Docker and Postgres For development; added accounts, follows, JamBase concerts and upcoming pages, Created Roadmap. | 6.0 |
| 12/01/2026 | Design and planning with Professor Reynolds. | 0.5 |
| 12/02/2026 | Added privacy policy, account deletion, profile page, artist groups and favorites, per-user genres, concert ranking, tours and calendar export, YouTube 30-day refresh, better logging and retries. | 4.0 |
| 12/02/2026 | Testing: added Python and dashboard test suites with 80% coverage thresholds. | 1.0 |
| 12/02/2026 | UI/UX design. | 3.0 |
| 12/03/2026 | UI implementation and fixing: new front-end design, live landing page demos, miles wording and tab titles. | 4.0 |
| 12/03/2026 | Data scraping and other research: ran the data ingest, researched artist images and sources for upcoming releases. | 5.0 |
| 12/07/2026 | Hosting and polish: put the site online on Render with Neon, moved the scheduled ingest to GitHub Actions and retired BigQuery, fixed the MusicBrainz User-Agent and Tours map errors, added artist photos to the concert album, group frames and release TV, added a TV tour-stops channel, made a demo account, and wrote the system design page. | 4.0 |
| 12/09/2026 | Final presentation and final presentation prep. | 2.0 |
| Class days | In class collaboration | 4.0 |
| **Total** | | **34.0** |
