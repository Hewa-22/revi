"""
The local database (SQLite): a single file, data/study.db.

How the database grows with the app:
each stage that needs new tables adds one step to MIGRATIONS below. The database
remembers how many steps it already did (PRAGMA user_version), so each step runs
only once, and your data is never deleted.
"""
import sqlite3
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

MIGRATIONS = [
    # Step 1 (Stage 1): subjects and files
    """
    -- One row per subject folder inside Etudes.
    -- صف واحد لكل مجلد مادة داخل مجلد الدراسة.
    CREATE TABLE subjects (
        id     INTEGER PRIMARY KEY,
        name   TEXT NOT NULL UNIQUE,        -- folder name, e.g. Analyse / اسم المجلد
        active INTEGER NOT NULL DEFAULT 1   -- 1 = folder exists, 0 = folder gone / 1 = موجود، 0 = اختفى
    );

    -- One row per course file. / صف واحد لكل ملف مقرر.
    CREATE TABLE files (
        id         INTEGER PRIMARY KEY,
        subject_id INTEGER NOT NULL REFERENCES subjects (id),
        rel_path   TEXT NOT NULL UNIQUE,    -- path inside Etudes, e.g. Analyse/chap1.pdf / المسار داخل المجلد
        size       INTEGER NOT NULL,        -- in bytes / بالبايت
        mtime_ns   INTEGER NOT NULL,        -- last modification time / وقت آخر تعديل
        sha256     TEXT NOT NULL,           -- fingerprint of the content / بصمة المحتوى
        event      TEXT NOT NULL,           -- last thing that happened: new, changed, moved, missing / آخر ما حدث
        event_at   TEXT NOT NULL,           -- when it happened / متى حدث
        first_seen TEXT NOT NULL            -- when the app first saw the file / أول مرة رآه البرنامج
    );

    -- Makes "find a file with this fingerprint" fast. / يجعل البحث عن ملف ببصمة معيّنة سريعاً.
    CREATE INDEX files_by_hash ON files (sha256);
    """,
    # Step 2 (Stage 2): display names
    """
    -- The name the app shows instead of the file name (the real file is never renamed).
    -- الاسم الذي يعرضه البرنامج بدلاً من اسم الملف (لا يُعاد تسمية الملف الحقيقي أبداً).
    ALTER TABLE files ADD COLUMN auto_name TEXT;       -- guessed for free on this PC / مُخمَّن مجاناً على هذا الحاسوب
    ALTER TABLE files ADD COLUMN auto_name_hash TEXT;  -- rules version + fingerprint it was guessed from / نسخة القواعد + البصمة
    ALTER TABLE files ADD COLUMN manual_name TEXT;     -- your own name: it always wins / اسمك أنت: له الأولوية دائماً
    """,
    # Step 3 (Stage 3): course websites
    """
    ALTER TABLE subjects ADD COLUMN start_url TEXT;        -- the course website, if any / موقع المقرر إن وُجد
    ALTER TABLE subjects ADD COLUMN last_site_check TEXT;  -- last download of the site / آخر تحميل للموقع

    -- Pages and documents downloaded from a course website.
    -- Their paths are inside the subject folder, e.g. "Site web/chap1.html".
    -- الصفحات والمستندات المحمّلة من موقع مقرر. مساراتها داخل مجلد المادة.
    CREATE TABLE web_pages (
        id            INTEGER PRIMARY KEY,
        subject_id    INTEGER NOT NULL REFERENCES subjects (id),
        url           TEXT NOT NULL,
        kind          TEXT NOT NULL,   -- page or document / صفحة أو مستند
        rel_path      TEXT NOT NULL,   -- where it is saved / أين حُفظ
        etag          TEXT,            -- what the server said, to ask "changed since?" / لنسأل «هل تغيّر منذ؟»
        last_modified TEXT,
        fingerprint   TEXT,            -- of the visible text (pages) or the content (documents) / بصمة
        status        TEXT NOT NULL,   -- ok, or removed (from the site) / موجود، أو حُذف من الموقع
        note          TEXT,            -- e.g. no_text: almost no text (may need JavaScript)
        first_seen    TEXT NOT NULL,
        last_checked  TEXT NOT NULL,
        UNIQUE (subject_id, url)
    );

    -- Files that course pages link to on OTHER sites: only downloaded when you click.
    -- ملفات تشير إليها صفحات المقرر على مواقع أخرى: لا تُحمَّل إلا عندما تنقر.
    CREATE TABLE external_files (
        id            INTEGER PRIMARY KEY,
        subject_id    INTEGER NOT NULL REFERENCES subjects (id),
        url           TEXT NOT NULL,
        found_on      TEXT NOT NULL,   -- the course page that links to it / صفحة المقرر التي تشير إليه
        status        TEXT NOT NULL,   -- listed, or downloaded / مُدرج، أو حُمِّل
        rel_path      TEXT,            -- where it was saved, inside the subject folder / أين حُفظ
        etag          TEXT,
        last_modified TEXT,
        first_seen    TEXT NOT NULL,
        last_seen     TEXT NOT NULL,
        UNIQUE (subject_id, url)
    );
    """,
    # Step 4 (Stage 4): AI analysis
    """
    -- The clean name the AI gives a file (it never replaces a name you typed).
    -- الاسم النظيف الذي يعطيه الذكاء الاصطناعي لملف (لا يحلّ أبداً محل اسم كتبته أنت).
    ALTER TABLE files ADD COLUMN ai_name TEXT;             -- in French / بالفرنسية
    ALTER TABLE files ADD COLUMN ai_name_translated TEXT;  -- its translation / ترجمته
    ALTER TABLE files ADD COLUMN document_type TEXT;       -- cours, serie, tp... / نوع المستند

    -- Where the file is in the analysis. The state only counts for the fingerprint in
    -- analysis_hash: when the file changes, it is "waiting" again.
    -- أين وصل الملف في التحليل. الحالة صالحة فقط للبصمة المحفوظة في analysis_hash:
    -- عندما يتغيّر الملف، يعود «في الانتظار».
    ALTER TABLE files ADD COLUMN analysis TEXT;            -- empty = waiting, queued, done, skipped, failed
    ALTER TABLE files ADD COLUMN analysis_hash TEXT;
    ALTER TABLE files ADD COLUMN analysis_provider TEXT;   -- claude, fake...
    ALTER TABLE files ADD COLUMN analysis_note TEXT;       -- why it failed / سبب الفشل
    ALTER TABLE files ADD COLUMN analysis_at TEXT;

    -- The length of the file's text, measured once per fingerprint (for the estimates).
    -- طول نص الملف، يُقاس مرة واحدة لكل بصمة (من أجل التقديرات).
    ALTER TABLE files ADD COLUMN text_chars INTEGER;
    ALTER TABLE files ADD COLUMN text_scanned INTEGER;     -- 1 = a scan or a photo: needs OCR / يحتاج OCR
    ALTER TABLE files ADD COLUMN text_hash TEXT;

    -- Every answer of the AI, kept by fingerprint: the same content is never sent twice.
    -- كل جواب للذكاء الاصطناعي، محفوظ حسب البصمة: نفس المحتوى لا يُرسل مرتين أبداً.
    CREATE TABLE analyses (
        sha256     TEXT PRIMARY KEY,
        provider   TEXT NOT NULL,
        model      TEXT,
        result     TEXT NOT NULL,   -- the checked answer for this file, as JSON / الجواب المفحوص، بصيغة JSON
        created_at TEXT NOT NULL
    );

    -- What the AI found. Each row belongs to the file it comes from.
    -- ما وجده الذكاء الاصطناعي. كل صف ينتمي إلى الملف الذي جاء منه.
    CREATE TABLE sections (
        id               INTEGER PRIMARY KEY,
        file_id          INTEGER NOT NULL REFERENCES files (id),
        position         INTEGER NOT NULL,   -- order in the file / الترتيب في الملف
        title_fr         TEXT NOT NULL,
        title_translated TEXT,
        start_page       INTEGER,
        end_page         INTEGER,
        est_minutes      INTEGER,
        difficulty       INTEGER,            -- 1 (easy) to 5 (very hard) / من 1 (سهل) إلى 5 (صعب جداً)
        keywords_en      TEXT,               -- JSON list / قائمة JSON
        keywords_fr      TEXT,
        -- ok, or removed: gone from a new version of the file. The row is kept, so your
        -- progress (Stage 9) is not lost if the section comes back.
        -- ok، أو removed: اختفى من نسخة جديدة للملف. نحتفظ بالصف، حتى لا يضيع تقدّمك.
        status           TEXT NOT NULL DEFAULT 'ok'
    );
    CREATE INDEX sections_by_file ON sections (file_id);

    CREATE TABLE deadlines (
        id               INTEGER PRIMARY KEY,
        file_id          INTEGER NOT NULL REFERENCES files (id),
        title_fr         TEXT NOT NULL,
        title_translated TEXT,
        kind             TEXT NOT NULL,      -- examen, test, rendu, inscription, presentation, autre
        due_date         TEXT NOT NULL,      -- YYYY-MM-DD
        due_time         TEXT,               -- HH:MM
        source_quote     TEXT,               -- the sentence that gives the date / الجملة التي تعطي التاريخ
        confidence       TEXT,               -- high, medium, low
        -- to_check (found by the AI, not checked by you yet), confirmed (Stage 8),
        -- or source_removed (the page left the website).
        -- to_check (وجده الذكاء ولم تتحقق منه بعد)، confirmed (المرحلة 8)، أو source_removed (حُذفت الصفحة من الموقع).
        status           TEXT NOT NULL DEFAULT 'to_check'
    );
    CREATE INDEX deadlines_by_file ON deadlines (file_id);

    CREATE TABLE activities (
        id               INTEGER PRIMARY KEY,
        file_id          INTEGER NOT NULL REFERENCES files (id),
        title_fr         TEXT NOT NULL,
        title_translated TEXT,
        kind             TEXT NOT NULL,      -- tp, serie, labo, projet, presentation, quiz, autre
        due_date         TEXT,
        week             INTEGER,
        required         INTEGER NOT NULL    -- 1 = mandatory / إلزامي
    );

    CREATE TABLE grading_rules (
        id             INTEGER PRIMARY KEY,
        file_id        INTEGER NOT NULL REFERENCES files (id),
        component      TEXT NOT NULL,        -- e.g. Examen écrit / مثلاً: الامتحان الكتابي
        weight_percent REAL,
        minimum_grade  REAL,
        note           TEXT
    );

    -- Every AI call: to count the calls of the day, and to see what they used.
    -- كل استدعاء للذكاء الاصطناعي: لعدّ استدعاءات اليوم، ولرؤية ما استعملته.
    CREATE TABLE ai_calls (
        id         INTEGER PRIMARY KEY,
        started_at TEXT NOT NULL,
        provider   TEXT NOT NULL,
        model      TEXT,
        files      INTEGER NOT NULL,         -- how many files the call covered / كم ملفاً شمل
        chars      INTEGER NOT NULL,
        tokens_in  INTEGER,
        tokens_out INTEGER,
        seconds    REAL,
        outcome    TEXT NOT NULL,            -- ok, bad_answer, not_available
        detail     TEXT
    );
    """,
    # Step 5 (Stage 5): subject colours
    """
    -- Only the NUMBER of the colour (0-9). theme.qss says what it looks like in light and dark mode.
    -- رقم اللون فقط (0-9). ملف theme.qss يقول كيف يبدو في الوضع الفاتح والداكن.
    ALTER TABLE subjects ADD COLUMN color INTEGER;
    """,
    # Step 6 (Stage 6): Fiche de cours and updates
    """
    -- Files the app makes itself (the Fiche de cours PDF). The scanner skips them,
    -- so they are never shown as course files and never sent to the AI.
    -- ملفات يصنعها البرنامج بنفسه (ملف PDF لبطاقة المقرر). الماسح يتجاهلها،
    -- فلا تظهر أبداً كملفات مقرر ولا تُرسل أبداً إلى الذكاء الاصطناعي.
    CREATE TABLE generated_files (
        id         INTEGER PRIMARY KEY,
        subject_id INTEGER NOT NULL REFERENCES subjects (id),
        rel_path   TEXT NOT NULL UNIQUE,   -- inside Etudes / داخل مجلد الدراسة
        kind       TEXT NOT NULL,          -- fiche
        sha256     TEXT,
        created_at TEXT NOT NULL
    );

    -- What each subject's fiche contained last time, to write its "What changed" box.
    -- ما احتوته بطاقة كل مادة في المرة السابقة، لكتابة مربع «ما الذي تغيّر».
    CREATE TABLE fiches (
        subject_id INTEGER PRIMARY KEY REFERENCES subjects (id),
        built_at   TEXT NOT NULL,
        snapshot   TEXT NOT NULL,          -- JSON: the contents / المحتوى
        changes    TEXT NOT NULL           -- JSON list: the "What changed" lines / أسطر «ما الذي تغيّر»
    );

    -- 1 = the other site has a new version of this downloaded file ("Download new version").
    -- 1 = الموقع الآخر فيه نسخة جديدة من هذا الملف المحمّل («تحميل النسخة الجديدة»).
    ALTER TABLE external_files ADD COLUMN update_available INTEGER NOT NULL DEFAULT 0;
    """,
    # Step 7 (Stage 7): text read by Windows OCR
    """
    -- What Windows text recognition (OCR) read in a scan or a photo, kept by the file's
    -- fingerprint: a scan is read only once, and a copy of it is never read again.
    -- ما قرأه التعرّف على النص في ويندوز (OCR) في مسح ضوئي أو صورة، محفوظ حسب بصمة الملف:
    -- يُقرأ المسح مرة واحدة فقط، ونسخته لا تُقرأ من جديد أبداً.
    CREATE TABLE ocr_texts (
        sha256   TEXT PRIMARY KEY,
        status   TEXT NOT NULL,       -- ok, too_little (needs page images), failed
        text     TEXT NOT NULL,       -- with "=== Page N ===" lines, like extract.py / مع أسطر الصفحات
        pages    INTEGER,
        language TEXT,                -- fr-FR...
        note     TEXT,                -- why, when it is not "ok" / السبب، عندما لا تكون "ok"
        read_at  TEXT NOT NULL
    );
    -- files.text_scanned now says: 0 = has text, 1 = a scan waiting for OCR,
    -- 2 = OCR found almost no text: the page images can be sent to the AI (after asking).
    -- files.text_scanned يقول الآن: 0 = فيه نص، 1 = مسح ينتظر OCR،
    -- 2 = لم يجد OCR نصاً تقريباً: يمكن إرسال صور الصفحات إلى الذكاء الاصطناعي (بعد السؤال).
    """,
    # Step 8 (Stage 8): the study view
    """
    -- The study pack of a lecture (goals, glossary, practice questions), by the file's fingerprint:
    -- a changed lecture is offered a new pack. status "later": you answered "Later", so the app
    -- does not ask again by itself (the "Prepare study pack" button stays).
    -- حقيبة الدراسة لمحاضرة (الأهداف، المسرد، أسئلة التدريب)، حسب بصمة الملف: المحاضرة
    -- المتغيّرة تُعرض عليها حقيبة جديدة. الحالة "later": أجبت «لاحقاً»، فلا يسأل البرنامج من جديد
    -- من تلقاء نفسه (يبقى زر «جهّز حقيبة الدراسة»).
    CREATE TABLE study_packs (
        sha256   TEXT PRIMARY KEY,
        status   TEXT NOT NULL,       -- ready, later
        pack     TEXT,                -- JSON, when ready / عند الجاهزية
        provider TEXT,
        model    TEXT,
        made_at  TEXT NOT NULL
    );

    -- Explanations of sections, one per language: asking again shows the saved one.
    -- شروح الأقسام، واحد لكل لغة: السؤال من جديد يُظهر المحفوظ.
    CREATE TABLE explanations (
        section_id INTEGER NOT NULL REFERENCES sections (id),
        language   TEXT NOT NULL,     -- en, ar, fr
        text       TEXT NOT NULL,     -- Markdown
        provider   TEXT,
        model      TEXT,
        made_at    TEXT NOT NULL,
        PRIMARY KEY (section_id, language)
    );

    -- The page you reached in the in-app reader ("where did I stop?").
    -- الصفحة التي وصلت إليها في القارئ داخل البرنامج («أين توقفت؟»).
    CREATE TABLE reading (
        file_id INTEGER PRIMARY KEY REFERENCES files (id),
        page    INTEGER NOT NULL,     -- 1 = the first page / 1 = الصفحة الأولى
        read_at TEXT NOT NULL
    );
    """,
    # Step 9 (Stage 8b): your dates and activities
    """
    -- On the dates and activities the AI found: you ticked it done, or you deleted or corrected
    -- it (hidden). A new analysis keeps both, so a deleted date does not come back.
    -- على المواعيد والأنشطة التي وجدها الذكاء الاصطناعي: أشرت إليه كمنجز، أو حذفته أو صحّحته
    -- (مخفي). التحليل الجديد يحتفظ بهما، فالموعد المحذوف لا يعود.
    ALTER TABLE deadlines ADD COLUMN done INTEGER NOT NULL DEFAULT 0;
    ALTER TABLE deadlines ADD COLUMN hidden INTEGER NOT NULL DEFAULT 0;
    ALTER TABLE activities ADD COLUMN done INTEGER NOT NULL DEFAULT 0;
    ALTER TABLE activities ADD COLUMN hidden INTEGER NOT NULL DEFAULT 0;

    -- Dates and activities you added, or corrected (then file_id is the file the AI found them in).
    -- A new analysis never changes them.
    -- مواعيد وأنشطة أضفتها، أو صحّحتها (عندها file_id هو الملف الذي وجدها فيه الذكاء الاصطناعي).
    -- التحليل الجديد لا يغيّرها أبداً.
    CREATE TABLE own_deadlines (
        id               INTEGER PRIMARY KEY,
        subject_id       INTEGER NOT NULL REFERENCES subjects (id),
        file_id          INTEGER REFERENCES files (id),
        title            TEXT NOT NULL,
        title_translated TEXT,
        kind             TEXT NOT NULL,   -- examen, test, rendu, inscription, presentation, autre
        due_date         TEXT NOT NULL,   -- YYYY-MM-DD
        due_time         TEXT,            -- HH:MM
        done             INTEGER NOT NULL DEFAULT 0,
        made_at          TEXT NOT NULL
    );
    CREATE TABLE own_activities (
        id               INTEGER PRIMARY KEY,
        subject_id       INTEGER NOT NULL REFERENCES subjects (id),
        file_id          INTEGER REFERENCES files (id),
        title            TEXT NOT NULL,
        title_translated TEXT,
        kind             TEXT NOT NULL,   -- tp, serie, labo, projet, presentation, quiz, autre
        due_date         TEXT,
        week             TEXT,            -- its week on the Activities page ("A03"), or empty / أسبوعه
        required         INTEGER NOT NULL DEFAULT 1,
        done             INTEGER NOT NULL DEFAULT 0,
        made_at          TEXT NOT NULL
    );
    """,
    # Step 10 (Stage 9): your progress
    """
    -- A section you marked studied (when), or "Hard". A new analysis keeps the section's row
    -- when its title is the same, so these stay.
    -- قسم أشرت إليه كمدروس (متى)، أو «صعب». التحليل الجديد يحتفظ بصف القسم عندما يبقى عنوانه
    -- نفسه، فتبقى هذه.
    ALTER TABLE sections ADD COLUMN studied_at TEXT;
    ALTER TABLE sections ADD COLUMN hard INTEGER NOT NULL DEFAULT 0;

    -- Your study time on a section: a focus-timer block (or part of one), or time you added by hand.
    -- وقت دراستك لقسم: فترة من مؤقّت التركيز (أو جزء منها)، أو وقت أضفته بيدك.
    CREATE TABLE study_log (
        id         INTEGER PRIMARY KEY,
        section_id INTEGER NOT NULL REFERENCES sections (id),
        seconds    INTEGER NOT NULL,
        how        TEXT NOT NULL,       -- timer, hand
        logged_at  TEXT NOT NULL
    );
    CREATE INDEX study_log_by_section ON study_log (section_id);
    """,
    # Step 11 (Stage 9b): practice
    """
    -- The practice questions of the study packs, one row each (a "card"), with its next review.
    -- A question keeps its row, and so its review dates, when the lecture's pack is made again
    -- with the same question text.
    -- أسئلة التدريب في حقائب الدراسة، صف لكل سؤال («بطاقة»)، مع مراجعته القادمة. يحتفظ السؤال
    -- بصفّه، وبالتالي بمواعيد مراجعته، عندما تُصنع حقيبة المحاضرة من جديد بنص السؤال نفسه.
    CREATE TABLE cards (
        id                  INTEGER PRIMARY KEY,
        file_id             INTEGER NOT NULL REFERENCES files (id),
        section_id          INTEGER REFERENCES sections (id),   -- the section it is about / القسم الذي يخصّه
        pack_sha256         TEXT NOT NULL,     -- the study pack it comes from / حقيبة الدراسة التي جاء منها
        pack_made_at        TEXT NOT NULL,     -- ... and when that pack was made / ومتى صُنعت
        provider            TEXT,              -- claude, fake: the pretend AI's questions hide with a real AI
        position            INTEGER NOT NULL,  -- its order in the pack / ترتيبه في الحقيبة
        kind                TEXT NOT NULL,     -- flashcard, choice
        question            TEXT NOT NULL,     -- in French / بالفرنسية
        question_translated TEXT,
        answer              TEXT NOT NULL,
        answer_translated   TEXT,
        choices             TEXT,              -- choice only: JSON list, in French / قائمة JSON
        correct             INTEGER,           -- choice only: the position of the right one / موضع الصحيح
        -- ok, removed (by you: never asked again), or old (not in the lecture's new pack).
        -- ok، أو removed (حذفته أنت: لا يُسأل أبداً)، أو old (ليس في الحقيبة الجديدة للمحاضرة).
        state               TEXT NOT NULL DEFAULT 'ok',
        step                INTEGER NOT NULL DEFAULT 0,   -- steps climbed on 1, 3, 7, 14... days / الدرجات
        due_date            TEXT,              -- YYYY-MM-DD: its next review; empty = never answered
        answered_at         TEXT,              -- your last answer / آخر جواب لك
        made_at             TEXT NOT NULL
    );
    CREATE INDEX cards_by_file ON cards (file_id);
    CREATE INDEX cards_by_due ON cards (due_date);

    -- Every answer you gave. Only first tries: the second try at the end of a session is not saved.
    -- كل جواب أعطيته. المحاولات الأولى فقط: المحاولة الثانية في نهاية الجلسة لا تُحفظ.
    CREATE TABLE reviews (
        id          INTEGER PRIMARY KEY,
        card_id     INTEGER NOT NULL REFERENCES cards (id),
        day         TEXT NOT NULL,             -- YYYY-MM-DD
        answered_at TEXT NOT NULL,
        result      TEXT NOT NULL,             -- knew, not_yet, guessed
        mode        TEXT NOT NULL,             -- daily (counts in the 20 a day), more, hand
        moved       INTEGER NOT NULL DEFAULT 1 -- 0 = the review date did not change / لم يتغيّر موعد المراجعة
    );
    CREATE INDEX reviews_by_card ON reviews (card_id);
    CREATE INDEX reviews_by_day ON reviews (day);
    """,
    # Step 12 (fix of 2026-11-11): web pages without their menus
    """
    -- The text of a web page is now its lesson only, without the site's menus, header and footer.
    -- Its length is measured again (text_hash is the mark "measured for this version of the
    -- file"): the estimates shown before an analysis are then right.
    -- نص صفحة الويب هو الآن درسها فقط، بدون قوائم الموقع ورأسه وتذييله. يُقاس طوله من جديد
    -- (text_hash هو علامة «قيس لهذه النسخة من الملف»): فتصبح التقديرات الظاهرة قبل التحليل صحيحة.
    UPDATE files SET text_hash = NULL
    WHERE lower(rel_path) LIKE '%.html' OR lower(rel_path) LIKE '%.htm'
       OR lower(rel_path) LIKE '%.mhtml' OR lower(rel_path) LIKE '%.mht';
    """,
    # Step 13 (Stage 12a): the study plan
    """
    -- Days with no study blocks ("Day off").
    CREATE TABLE days_off (
        day TEXT PRIMARY KEY              -- YYYY-MM-DD
    );
    -- Your vacations: 'rest' (no blocks at all) or 'study' (planned like a weekend day).
    CREATE TABLE vacations (
        id        INTEGER PRIMARY KEY,
        first_day TEXT NOT NULL,          -- YYYY-MM-DD
        last_day  TEXT NOT NULL,
        kind      TEXT NOT NULL DEFAULT 'rest',
        title     TEXT
    );
    -- 0: the subject gets no study blocks (the "In the plan" switch).
    ALTER TABLE subjects ADD COLUMN in_plan INTEGER NOT NULL DEFAULT 1;
    """,
    # Step 14 (Stage 12d): what an exam covers, changed by you
    """
    -- An exam is known by its subject, day and kind (a new analysis writes the AI's rows again,
    -- with new ids). One row per lecture you added (covered = 1) or took out (covered = 0).
    CREATE TABLE exam_scope (
        subject_id INTEGER NOT NULL REFERENCES subjects (id),
        due_date   TEXT NOT NULL,         -- YYYY-MM-DD
        kind       TEXT NOT NULL,         -- examen or test
        file_id    INTEGER NOT NULL REFERENCES files (id),
        covered    INTEGER NOT NULL,
        PRIMARY KEY (subject_id, due_date, kind, file_id)
    );
    """,
    # Step 15 (Stage 10): the pop-ups and the Inbox
    """
    -- One row per pop-up the app made: shown as a card or not, it is in the Inbox. Its texts are
    -- made when they are shown (the interface language can change): the row keeps its kind and
    -- the values of its texts and buttons.
    CREATE TABLE messages (
        id         INTEGER PRIMARY KEY,
        key        TEXT NOT NULL UNIQUE,  -- what it is about: "late:<date's key>:<day>", "hard:<section id>"...
        kind       TEXT NOT NULL,         -- late, due, exam, analyze, soon, plan, stopped, quiet, hard, behind, revision
        urgent     INTEGER NOT NULL,
        subject_id INTEGER,
        data       TEXT NOT NULL,         -- JSON: the values of its texts and buttons
        made_at    TEXT NOT NULL,
        shown_at   TEXT,                  -- when it appeared as a card; empty: not (yet)
        later_day  TEXT,                  -- "Later": it may appear again from this day (YYYY-MM-DD)
        read_at    TEXT,
        done_at    TEXT,                  -- answered with one of its buttons: never again
        deleted    INTEGER NOT NULL DEFAULT 0
    );
    """,
    # Step 16 (Stage 15): marks
    """
    -- The parts of a subject's grade, e.g. "Examen écrit" 60 % and "TP" 40 %.
    CREATE TABLE mark_parts (
        id         INTEGER PRIMARY KEY,
        subject_id INTEGER NOT NULL REFERENCES subjects (id),
        name       TEXT NOT NULL,
        weight     REAL NOT NULL,         -- % of the subject's grade
        minimum    REAL,                  -- its average must reach it (a condition); empty: none
        dates_kind TEXT,                  -- its grades come from the subject's dates of this kind: examen, test, rendu
        position   INTEGER NOT NULL DEFAULT 0
    );
    -- Your grades. The grade of a date keeps the date's day, kind and title: it stays linked after a
    -- new analysis. No grade and no level: "not graded" (a date that gives no grade).
    CREATE TABLE marks (
        id         INTEGER PRIMARY KEY,
        subject_id INTEGER NOT NULL REFERENCES subjects (id),
        part_id    INTEGER NOT NULL REFERENCES mark_parts (id),
        title      TEXT NOT NULL,
        grade      REAL,                  -- 1 to 6
        level      TEXT,                  -- or a level: TBA, A, NA (config.json says what it counts as)
        weight     REAL NOT NULL DEFAULT 1,  -- inside its part
        day        TEXT,
        date_kind  TEXT,
        made_at    TEXT NOT NULL
    );
    CREATE INDEX marks_by_subject ON marks (subject_id);
    ALTER TABLE subjects ADD COLUMN mark_goal REAL;          -- your goal (e.g. 5.0); empty: none
    ALTER TABLE subjects ADD COLUMN mark_weight REAL;        -- in the average of all subjects (e.g. ECTS); empty: 1
    ALTER TABLE subjects ADD COLUMN hand_ins_required INTEGER NOT NULL DEFAULT 0;  -- a condition
    """,
    # Step 17 (part 17a): the Cyberlearn calendar
    """
    -- The courses of the Cyberlearn calendar, each linked to a subject once (the app proposes one,
    -- you confirm it in Settings; confirmed with no subject: left out).
    CREATE TABLE calendar_courses (
        course     TEXT PRIMARY KEY,      -- the course's name in the calendar (its CATEGORIES)
        subject_id INTEGER REFERENCES subjects (id),
        proposed   INTEGER REFERENCES subjects (id),
        confirmed  INTEGER NOT NULL DEFAULT 0,
        seen_at    TEXT NOT NULL
    );
    -- The calendar's dates, kept by their UID: a new reading updates them.
    CREATE TABLE calendar_events (
        id         INTEGER PRIMARY KEY,
        uid        TEXT NOT NULL UNIQUE,
        course     TEXT NOT NULL,
        title      TEXT NOT NULL,
        kind       TEXT NOT NULL,         -- rendu, test, examen, autre
        due_date   TEXT NOT NULL,
        due_time   TEXT,
        removed    INTEGER NOT NULL DEFAULT 0,  -- a coming date that left the calendar
        hidden     INTEGER NOT NULL DEFAULT 0,  -- you deleted it, or your own row replaced it
        done       INTEGER NOT NULL DEFAULT 0,
        first_seen TEXT NOT NULL,
        last_seen  TEXT NOT NULL
    );
    -- Each reading of the calendar (its address is never written: it holds a key).
    CREATE TABLE calendar_checks (
        id         INTEGER PRIMARY KEY,
        checked_at TEXT NOT NULL,
        outcome    TEXT NOT NULL,         -- ok, failed
        events     INTEGER NOT NULL DEFAULT 0,
        detail     TEXT
    );
    """,
    # Step 18 (part 17b): when you logged in to Cyberlearn (only the moment: the session itself is never saved)
    """
    CREATE TABLE cyberlearn_logins (
        id           INTEGER PRIMARY KEY,
        logged_in_at TEXT NOT NULL
    );
    """,
    # Step 19 (part 17c): your Cyberlearn courses' files
    """
    -- A course's number on Cyberlearn and its full name (from your course list).
    ALTER TABLE calendar_courses ADD COLUMN moodle_id INTEGER;
    ALTER TABLE calendar_courses ADD COLUMN fullname TEXT;
    CREATE TABLE cyberlearn_files (
        id            INTEGER PRIMARY KEY,
        subject_id    INTEGER NOT NULL REFERENCES subjects (id),
        course_id     INTEGER NOT NULL,          -- the course's number on Cyberlearn
        item_key      TEXT NOT NULL,             -- what it is there: "resource:12", "folder:13:TP/tp1.zip", "file:<path>"
        kind          TEXT NOT NULL,             -- document or page
        url           TEXT NOT NULL,             -- its own address last time (a file's revision is in it)
        rel_path      TEXT NOT NULL,             -- where it is saved, inside the subject folder
        etag          TEXT,
        last_modified TEXT,
        fingerprint   TEXT,
        status        TEXT NOT NULL DEFAULT 'ok',  -- ok, removed (gone from the course: the file stays)
        first_seen    TEXT NOT NULL,
        last_checked  TEXT NOT NULL,
        UNIQUE (subject_id, item_key)
    );
    -- The folder of its subject a file on another site goes into: "Site web" or "Cyberlearn".
    ALTER TABLE external_files ADD COLUMN folder TEXT NOT NULL DEFAULT 'Site web';
    """,
    # Step 20 (part 17d): announced dates ("Cours 7 will be published on 1 December")
    """
    CREATE TABLE announced_dates (
        id         INTEGER PRIMARY KEY,
        subject_id INTEGER NOT NULL REFERENCES subjects (id),
        file_id    INTEGER REFERENCES files (id),  -- the AI's: the file that announces it
        item_key   TEXT,                           -- Cyberlearn's own note: its activity or section
        day        TEXT NOT NULL,                  -- YYYY-MM-DD
        time       TEXT,                           -- HH:MM when known
        what       TEXT NOT NULL,                  -- what comes ("Cours 7")
        quote      TEXT,                           -- the AI's sentence
        first_seen TEXT NOT NULL,
        done_at    TEXT                            -- the update made after its moment
    );
    CREATE INDEX announced_dates_subject ON announced_dates (subject_id, day);
    """,
    # Step 21 (2026-11-18): the delete buttons (to the Recycle Bin; the data is kept)
    """
    ALTER TABLE files ADD COLUMN deleted_at TEXT;      -- you deleted it with the app's button
    ALTER TABLE files ADD COLUMN trash_path TEXT;      -- where Windows put it in the Recycle Bin
    ALTER TABLE subjects ADD COLUMN deleted_at TEXT;
    ALTER TABLE subjects ADD COLUMN trash_path TEXT;
    """,
    # Step 22 (2026-11-18, the fix round F3): starting in the middle of the year
    """
    ALTER TABLE files ADD COLUMN studied_before TEXT;   -- you ticked it: studied before the app (when)
    ALTER TABLE subjects ADD COLUMN placed_at TEXT;     -- "Where are you in your subjects?" was answered (when)
    """,
    # Step 23 (2026-11-19, the third round H2): study products asked for a lecture not analyzed yet
    """
    CREATE TABLE pending_products (
        file_id    INTEGER PRIMARY KEY REFERENCES files (id),
        parts      TEXT NOT NULL,     -- JSON list: introduction, summary, goals, glossary, questions
        languages  TEXT NOT NULL,     -- JSON list: en, ar, fr
        asked_at   TEXT NOT NULL
    );
    """,
    # Step 24 (2026-11-19, the fourth round I2): when a date or an activity was ticked done (a date ticked
    # today stays at the end of Today's list, green, until the day ends)
    """
    ALTER TABLE deadlines ADD COLUMN done_at TEXT;
    ALTER TABLE activities ADD COLUMN done_at TEXT;
    ALTER TABLE own_deadlines ADD COLUMN done_at TEXT;
    ALTER TABLE own_activities ADD COLUMN done_at TEXT;
    ALTER TABLE calendar_events ADD COLUMN done_at TEXT;
    """,
    # Step 25 (2026-11-19, the fifth round J6): a section that is not for studying (the teacher's presentation,
    # contact, help): shown in light yellow, out of the plan and the progress; who said so: ai, rule or you
    """
    ALTER TABLE sections ADD COLUMN for_study INTEGER NOT NULL DEFAULT 1;
    ALTER TABLE sections ADD COLUMN for_study_by TEXT;
    """,
    # Step 26 (2026-11-19, the fifth round J8): a short summary of one section, per language
    """
    CREATE TABLE section_summaries (
        section_id INTEGER NOT NULL REFERENCES sections (id),
        language   TEXT NOT NULL,     -- en, ar, fr
        text       TEXT NOT NULL,     -- Markdown
        provider   TEXT,
        model      TEXT,
        made_at    TEXT NOT NULL,
        PRIMARY KEY (section_id, language)
    );
    """,
    # Step 27 (2026-11-20, the sixth round K4): what to do for an activity, one short sentence by the AI
    """
    ALTER TABLE activities ADD COLUMN todo TEXT;
    ALTER TABLE own_activities ADD COLUMN todo TEXT;
    """,
    # Step 28 (2026-11-21, the eighth round M5): your notes on a whole document (section_id 0) or on one of its
    # sections; never sent to the AI
    """
    CREATE TABLE notes (
        file_id    INTEGER NOT NULL REFERENCES files (id),
        section_id INTEGER NOT NULL DEFAULT 0,
        text       TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        PRIMARY KEY (file_id, section_id)
    );
    """,
    # Step 29 (2026-11-22, the tenth round O1): the finished parts of a long file whose analysis stopped in the
    # middle (the network, the limit, a bad answer): the next try sends only the missing parts
    """
    CREATE TABLE analysis_parts (
        sha256      TEXT NOT NULL,
        provider    TEXT NOT NULL,
        max_chars   INTEGER NOT NULL,   -- the length of a part: another one cuts the text differently
        translation TEXT NOT NULL,      -- the language of the answer's *_translated fields
        parts       INTEGER NOT NULL,   -- how many parts the text was cut into
        part        INTEGER NOT NULL,   -- 1 = the first
        answer      TEXT NOT NULL,      -- JSON: the Answer of this part
        made_at     TEXT NOT NULL,
        PRIMARY KEY (sha256, provider, max_chars, translation, part)
    );
    """,
    # Step 30 (stage 1, part 5p3, P16): a date or an activity that a new version of its file no longer gives, but that
    # you ticked, deleted or corrected, is kept (never shown): a new copy of the same date takes your decision
    """
    ALTER TABLE deadlines ADD COLUMN dropped_at TEXT;
    ALTER TABLE activities ADD COLUMN dropped_at TEXT;
    """,
    # Step 31 (stage 1, part 5l, P41): the part a date counts in, chosen by you when several parts take its kind
    # and its title does not say which; kept like a grade, by the date's day, kind and title
    """
    CREATE TABLE mark_choices (
        id         INTEGER PRIMARY KEY,
        subject_id INTEGER NOT NULL REFERENCES subjects (id),
        part_id    INTEGER NOT NULL REFERENCES mark_parts (id),
        day        TEXT NOT NULL,
        date_kind  TEXT NOT NULL,
        title      TEXT NOT NULL,
        made_at    TEXT NOT NULL
    );
    """,
    # Step 32 (stage 2, part 5d): O17, the addresses a page links to, read each time the page itself is read (JSON;
    # NULL until then), followed when the site says "not changed"; O22, when a check that could not reach the site
    # is tried again
    """
    ALTER TABLE web_pages ADD COLUMN links TEXT;
    ALTER TABLE subjects ADD COLUMN site_retry_at TEXT;
    """,
    # Step 33 (stage 5, part O11): your answers to a lecture's goals after studying it ("I can" or "Not yet"), by the
    # goal's plain text (a goal made again with the same words keeps its answer); marked_hard: the "Not yet" made its
    # section "Hard", so an "I can" takes that back
    """
    CREATE TABLE goal_checks (
        file_id     INTEGER NOT NULL REFERENCES files (id),
        goal        TEXT NOT NULL,
        answer      TEXT NOT NULL,
        section_id  INTEGER,
        marked_hard INTEGER NOT NULL DEFAULT 0,
        answered_at TEXT NOT NULL,
        PRIMARY KEY (file_id, goal)
    );
    """,
    # Step 34 (stage 5, Q4): a practice question's "why this answer is right", shown after you answer (NULL for the
    # questions made before), in the material's language and translated
    """
    ALTER TABLE cards ADD COLUMN why TEXT;
    ALTER TABLE cards ADD COLUMN why_translated TEXT;
    """,
    # Step 35 (stage 8, O13): an old exam's analysis by the AI (each exercise, its points, its kind and the parts of
    # this year's lectures it needs), and the similar exams made for an exam, with your points per exercise
    """
    CREATE TABLE old_exam_analyses (
        file_id        INTEGER PRIMARY KEY REFERENCES files (id) ON DELETE CASCADE,
        sha256         TEXT NOT NULL,
        correction_sha TEXT,
        provider       TEXT NOT NULL,
        model          TEXT,
        answer         TEXT NOT NULL,
        made_at        TEXT NOT NULL
    );
    CREATE TABLE mock_exams (
        id         INTEGER PRIMARY KEY,
        subject_id INTEGER NOT NULL REFERENCES subjects (id),
        due_date   TEXT NOT NULL,
        kind       TEXT NOT NULL,
        provider   TEXT NOT NULL,
        model      TEXT,
        exam       TEXT NOT NULL,
        points     TEXT,
        made_at    TEXT NOT NULL,
        tried_at   TEXT
    );
    """,
    # Step 36 (stage 8, O14): a lecture's exercises like the exam, and a série's hint and solution (kind "lecture" or
    # "serie"), each with what it was modelled on ("old_exam", "serie" or "")
    """
    CREATE TABLE practice_exercises (
        id        INTEGER PRIMARY KEY,
        file_id   INTEGER NOT NULL REFERENCES files (id) ON DELETE CASCADE,
        kind      TEXT NOT NULL,
        made_from TEXT,
        provider  TEXT NOT NULL,
        model     TEXT,
        made_at   TEXT NOT NULL,
        position  INTEGER NOT NULL,
        exercise  TEXT NOT NULL
    );
    """,
    # Step 37 (Q8a): when a check last found an address of a website new or changed (NULL: not since Q8, or in its
    # site's first download), whether a page's lesson links to other pages or files of the course (NULL: not read
    # whole since Q8), and when the last full check of a subject's website went well
    """
    ALTER TABLE web_pages ADD COLUMN changed_at TEXT;
    ALTER TABLE web_pages ADD COLUMN lists INTEGER;
    ALTER TABLE subjects ADD COLUMN full_site_check TEXT;
    """,
    # Step 38 (Q8b): the subject's website map (sitemap.xml) as last read, JSON: its address, ETag, date and
    # fingerprint ({"url": ""}: the site has none; NULL: never looked for)
    """
    ALTER TABLE subjects ADD COLUMN site_map TEXT;
    """,
    # Step 39 (R4e): which AI made each product of a study pack, JSON {product: [AI, model]} (NULL: every product by
    # the pack's own AI, as before R4)
    """
    ALTER TABLE study_packs ADD COLUMN makers TEXT;
    """,
    # Step 40 (R10): the AI page's queue of study products as it is now (the one being made first), so that a quit, a
    # restart of the PC or a crash loses nothing; `position` is its order
    """
    CREATE TABLE product_queue (
        position   INTEGER PRIMARY KEY,
        file_id    INTEGER NOT NULL REFERENCES files (id),
        parts      TEXT NOT NULL,     -- JSON list of study.PARTS
        languages  TEXT NOT NULL,     -- JSON list: en, ar, fr
        asked_at   TEXT NOT NULL      -- when it was chosen
    );
    """,
    # Step 41 (R7): your choices on Today's "You are behind" rows: a document's row hidden until a day, or the document
    # out of the plan ("Do not plan it", undone on its page)
    """
    CREATE TABLE plan_hidden (
        file_id    INTEGER PRIMARY KEY REFERENCES files (id),
        until      TEXT,              -- the last day its row stays hidden; NULL: not planned at all
        chosen_at  TEXT NOT NULL
    );
    """,
]

# How many subject colours the theme has (@subject0 ... @subject9 in theme.qss; a test checks it).
SUBJECT_COLORS = 10

# C3f: parts of the queries that join `files` and `subjects`: a file's name as the app shows it (yours, else the
# AI's, else the guess), the translation of the AI's name when that name is shown, and the address of the website's
# page or file it is.
FILE_NAME = "COALESCE(files.manual_name, files.ai_name, files.auto_name)"
FILE_NAME_TRANSLATED = "CASE WHEN files.manual_name IS NULL THEN files.ai_name_translated END"
FILE_URL = """(SELECT web_pages.url FROM web_pages
                WHERE web_pages.subject_id = files.subject_id
                  AND subjects.name || '/' || web_pages.rel_path = files.rel_path LIMIT 1)"""


def now_stamp() -> str:
    """Now, as the database keeps a moment ("2026-12-01T14:05:09")."""
    return datetime.now().isoformat(timespec="seconds")


def connect(path: Path | str) -> sqlite3.Connection:
    """Open (or create) the database and bring it up to date."""
    conn = sqlite3.connect(path)
    # Rows can be read by column name, like row["name"].
    conn.row_factory = sqlite3.Row
    # Ask SQLite to check the REFERENCES links between tables.
    conn.execute("PRAGMA foreign_keys = ON")
    _upgrade(conn)
    return conn


def open_copy(path: Path | str) -> sqlite3.Connection:
    """A copy of the database in memory, brought up to date, for tools that only read: the file
    itself is opened read-only and never changed."""
    source = sqlite3.connect(f"file:{quote(Path(path).as_posix(), safe='/:')}?mode=ro", uri=True)
    conn = sqlite3.connect(":memory:")
    source.backup(conn)
    source.close()
    conn.row_factory = sqlite3.Row
    _upgrade(conn)
    return conn


def _upgrade(conn: sqlite3.Connection) -> None:
    """Run the MIGRATIONS steps that this database has not done yet. P3: each step with its number in one
    transaction: a step cut in the middle (a crash, a power cut) is not half done, so the next start runs it again."""
    done = conn.execute("PRAGMA user_version").fetchone()[0]
    for number, sql in enumerate(MIGRATIONS, start=1):
        if number > done:
            try:
                # The ";" alone ends the step's last statement even when it has none.
                conn.executescript(f"BEGIN;\n{sql}\n;\nPRAGMA user_version = {number};\nCOMMIT;")
            except Exception:
                if conn.in_transaction:
                    conn.rollback()
                raise


def list_subjects(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    """Subjects whose folder exists, sorted by name (with their website, if any)."""
    return conn.execute(
        "SELECT id, name, start_url, color FROM subjects WHERE active = 1 ORDER BY name COLLATE NOCASE"
    ).fetchall()


def suggest_color(conn: sqlite3.Connection) -> int:
    """The colour used by the fewest subjects (the first one if several are equal)."""
    used = [0] * SUBJECT_COLORS
    for row in conn.execute("SELECT color FROM subjects WHERE active = 1 AND color IS NOT NULL"):
        used[row["color"] % SUBJECT_COLORS] += 1
    return used.index(min(used))


def assign_colors(conn: sqlite3.Connection) -> None:
    """Give every subject without a colour its own one (subjects made by hand in Explorer too)."""
    with conn:
        for row in conn.execute("SELECT id FROM subjects WHERE color IS NULL ORDER BY id").fetchall():
            conn.execute("UPDATE subjects SET color = ? WHERE id = ?", (suggest_color(conn), row["id"]))


def set_subject_color(conn: sqlite3.Connection, name: str, color: int) -> None:
    """Save the colour you chose for a subject (creates the subject if needed)."""
    with conn:
        conn.execute("INSERT OR IGNORE INTO subjects (name) VALUES (?)", (name,))
        conn.execute("UPDATE subjects SET color = ? WHERE name = ?", (color % SUBJECT_COLORS, name))


def list_files(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    """All known files, with the name of their subject, their display name and their analysis state.
    display_name = your own name if you typed one, else the AI's clean name, else the free guess
    (may be empty). name_source says which one it is: manual, ai or auto.
    name_translated = the translation of the AI's name, only when that name is shown."""
    return conn.execute(
        f"""
        SELECT files.id, files.rel_path, files.event, files.event_at, files.sha256, subjects.name AS subject,
               COALESCE(subjects.color, 0) AS subject_color,
               {FILE_NAME} AS display_name,
               files.manual_name IS NOT NULL AS name_is_manual,
               CASE WHEN files.manual_name IS NOT NULL THEN 'manual'
                    WHEN files.ai_name IS NOT NULL THEN 'ai' ELSE 'auto' END AS name_source,
               {FILE_NAME_TRANSLATED} AS name_translated,
               files.analysis, files.analysis_hash, files.analysis_provider, files.analysis_note,
               files.text_chars, files.text_scanned, files.text_hash
        FROM files JOIN subjects ON subjects.id = files.subject_id
        WHERE files.deleted_at IS NULL AND subjects.deleted_at IS NULL
        ORDER BY subjects.name COLLATE NOCASE, files.rel_path COLLATE NOCASE
        """
    ).fetchall()


def set_manual_name(conn: sqlite3.Connection, file_id: int, name: str | None) -> None:
    """Save the display name you typed. An empty name means: use the automatic name again.
    Only the database changes: the real file keeps its name."""
    name = (name or "").strip() or None
    with conn:
        conn.execute("UPDATE files SET manual_name = ? WHERE id = ?", (name, file_id))
