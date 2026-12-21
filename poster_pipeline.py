import argparse
import hashlib
import json
import logging
import os
import sqlite3
import sys
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, Dict, List, Optional

from dotenv import load_dotenv
from google import genai
from PIL import Image, ImageEnhance, ImageOps


BASE_DIR = Path(__file__).resolve().parent
DATABASE_PATH = BASE_DIR / "posters_kb.db"
LEGACY_DATABASE_PATH = BASE_DIR / "posters_knowledge.db"
LOG_DIR = BASE_DIR / "logs"
LOG_PATH = LOG_DIR / "pipeline.log"
SUPPORTED_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".pdf"}
FIELDS = ("department", "title", "summary", "full_text", "keywords")
_FTS5_AVAILABLE = True
LOGGER = logging.getLogger("poster_pipeline")


def configure_logging() -> None:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    if not any(
        isinstance(handler, logging.FileHandler)
        and Path(handler.baseFilename) == LOG_PATH
        for handler in LOGGER.handlers
    ):
        handler = logging.FileHandler(LOG_PATH, encoding="utf-8")
        handler.setFormatter(
            logging.Formatter(
                "%(asctime)s %(levelname)s %(message)s",
                datefmt="%Y-%m-%d %H:%M:%S",
            )
        )
        LOGGER.addHandler(handler)
    LOGGER.setLevel(logging.INFO)


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def create_database() -> None:
    with closing(sqlite3.connect(DATABASE_PATH)) as connection, connection:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS posters (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                file_name TEXT NOT NULL UNIQUE,
                department TEXT NOT NULL,
                title TEXT NOT NULL,
                summary TEXT NOT NULL,
                full_text TEXT NOT NULL,
                keywords TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                related_department TEXT NOT NULL DEFAULT '',
                source_path TEXT NOT NULL DEFAULT '',
                needs_review INTEGER NOT NULL DEFAULT 0,
                sha256 TEXT NOT NULL DEFAULT '',
                is_archived INTEGER NOT NULL DEFAULT 0,
                manual_notes TEXT NOT NULL DEFAULT '',
                processing_error TEXT NOT NULL DEFAULT ''
            )
            """
        )
        columns = {
            row[1] for row in connection.execute("PRAGMA table_info(posters)")
        }
        for column, definition in (
            ("related_department", "TEXT NOT NULL DEFAULT ''"),
            ("source_path", "TEXT NOT NULL DEFAULT ''"),
            ("needs_review", "INTEGER NOT NULL DEFAULT 0"),
            ("sha256", "TEXT NOT NULL DEFAULT ''"),
            ("is_archived", "INTEGER NOT NULL DEFAULT 0"),
            ("manual_notes", "TEXT NOT NULL DEFAULT ''"),
            ("processing_error", "TEXT NOT NULL DEFAULT ''"),
        ):
            if column not in columns:
                connection.execute(
                    f"ALTER TABLE posters ADD COLUMN {column} {definition}"
                )
        connection.execute(
            """
            UPDATE posters
            SET related_department = department
            WHERE related_department = ''
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS pipeline_migrations (
                name TEXT PRIMARY KEY
            )
            """
        )
        legacy_migrated = connection.execute(
            "SELECT 1 FROM pipeline_migrations WHERE name = 'posters_knowledge_v1'"
        ).fetchone()
        if (
            LEGACY_DATABASE_PATH != DATABASE_PATH
            and LEGACY_DATABASE_PATH.is_file()
            and not legacy_migrated
        ):
            _migrate_legacy_database(connection)
            connection.execute(
                "INSERT INTO pipeline_migrations (name) VALUES ('posters_knowledge_v1')"
            )
        _create_lookup_indexes(connection)
        _enable_fts5(connection)


def _create_lookup_indexes(connection: sqlite3.Connection) -> None:
    connection.execute(
        """
        CREATE INDEX IF NOT EXISTS posters_sha256_idx
        ON posters(sha256) WHERE sha256 != ''
        """
    )
    connection.execute(
        """
        CREATE INDEX IF NOT EXISTS posters_source_path_idx
        ON posters(source_path) WHERE source_path != ''
        """
    )


def _migrate_legacy_database(connection: sqlite3.Connection) -> None:
    with closing(sqlite3.connect(LEGACY_DATABASE_PATH)) as legacy:
        rows = legacy.execute(
            """
            SELECT file_name, department, title, summary, full_text, keywords,
                   created_at
            FROM posters
            """
        ).fetchall()
    connection.executemany(
        """
        INSERT OR IGNORE INTO posters
            (file_name, department, title, summary, full_text, keywords,
             created_at, related_department, source_path, needs_review)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, '', ?)
        """,
        (
            (
                file_name,
                department,
                title,
                summary,
                full_text,
                keywords,
                created_at,
                department,
                int(_needs_review(full_text)),
            )
            for (
                file_name,
                department,
                title,
                summary,
                full_text,
                keywords,
                created_at,
            ) in rows
        ),
    )


def _enable_fts5(connection: sqlite3.Connection) -> None:
    global _FTS5_AVAILABLE
    try:
        connection.execute(
            """
            CREATE VIRTUAL TABLE IF NOT EXISTS posters_fts USING fts5(
                title, department, full_text, keywords,
                content='posters', content_rowid='id'
            )
            """
        )
    except sqlite3.OperationalError as error:
        message = str(error).lower()
        if "fts5" not in message and "no such module" not in message:
            raise
        _FTS5_AVAILABLE = False
        print("تنبيه: FTS5 غير متاح؛ سيُستخدم البحث التقليدي LIKE.")
        return

    _FTS5_AVAILABLE = True
    connection.executescript(
        """
        CREATE TRIGGER IF NOT EXISTS posters_fts_insert AFTER INSERT ON posters BEGIN
            INSERT INTO posters_fts(rowid, title, department, full_text, keywords)
            VALUES (new.id, new.title, new.department, new.full_text, new.keywords);
        END;
        CREATE TRIGGER IF NOT EXISTS posters_fts_delete AFTER DELETE ON posters BEGIN
            INSERT INTO posters_fts(
                posters_fts, rowid, title, department, full_text, keywords
            ) VALUES (
                'delete', old.id, old.title, old.department, old.full_text, old.keywords
            );
        END;
        CREATE TRIGGER IF NOT EXISTS posters_fts_update
        AFTER UPDATE OF title, department, full_text, keywords ON posters BEGIN
            INSERT INTO posters_fts(
                posters_fts, rowid, title, department, full_text, keywords
            ) VALUES (
                'delete', old.id, old.title, old.department, old.full_text, old.keywords
            );
            INSERT INTO posters_fts(rowid, title, department, full_text, keywords)
            VALUES (new.id, new.title, new.department, new.full_text, new.keywords);
        END;
        """
    )
    connection.execute(
        "INSERT INTO posters_fts(posters_fts) VALUES ('rebuild')"
    )


def _needs_review(full_text: str) -> bool:
    text = full_text.strip()
    if len(text) < 60:
        return True
    meaningful = sum(character.isalnum() for character in text)
    return meaningful / len(text) < 0.45


def _deskew_image(image: Image.Image) -> Image.Image:
    if min(image.size) < 120:
        return image

    probe = image.copy()
    probe.thumbnail((512, 512), Image.Resampling.LANCZOS)
    best_angle = 0.0
    best_score = 0.0
    for step in range(-10, 11):
        angle = step * 0.5
        rotated = probe.rotate(
            angle,
            resample=Image.Resampling.BILINEAR,
            expand=True,
            fillcolor=255,
        )
        binary = rotated.point(lambda pixel: 255 if pixel < 180 else 0)
        projection = binary.getprojection()[1]
        score = sum(value * value for value in projection)
        if score > best_score:
            best_score = score
            best_angle = angle

    if best_angle and best_score > 0:
        upright_score = sum(
            value * value for value in
            probe.point(lambda pixel: 255 if pixel < 180 else 0).getprojection()[1]
        )
        if best_score > upright_score * 1.015:
            return image.rotate(
                best_angle,
                resample=Image.Resampling.BICUBIC,
                expand=True,
                fillcolor=255,
            )
    return image


def _preprocess_image(image: Image.Image) -> Image.Image:
    try:
        processed = ImageOps.exif_transpose(image).convert("L")
        if min(processed.size) < 120:
            print("تنبيه: الصورة صغيرة جداً؛ ستُكبّر محاولةً لتحسين القراءة.")
            scale = min(3, max(2, 120 / min(processed.size)))
            processed = processed.resize(
                (
                    round(processed.width * scale),
                    round(processed.height * scale),
                ),
                Image.Resampling.LANCZOS,
            )
        processed.thumbnail((2400, 2400), Image.Resampling.LANCZOS)
        processed = ImageOps.autocontrast(processed)
        processed = ImageEnhance.Contrast(processed).enhance(1.35)
        try:
            processed = _deskew_image(processed)
        except (OSError, ValueError, ZeroDivisionError) as error:
            print(f"تنبيه: تعذّر تصحيح ميل الصورة، ستُعالج كما هي: {error}")
        return processed
    except (OSError, ValueError) as error:
        print(f"تنبيه: تعذّرت المعالجة المسبقة، ستُرسل الصورة الأصلية: {error}")
        return image.convert("RGB")


def _get_client() -> genai.Client:
    load_dotenv(BASE_DIR / ".env")
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        raise RuntimeError(
            "لم يتم تعيين GEMINI_API_KEY. أضف مفتاح Gemini إلى ملف .env."
        )
    return genai.Client(api_key=api_key)


def _store_poster(
    image: Image.Image,
    file_name: str,
    source_path: str,
    sha256: str,
) -> Optional[Dict[str, Any]]:
    with closing(sqlite3.connect(DATABASE_PATH)) as connection, connection:
        existing = _find_existing_record(connection, file_name, source_path, sha256)
        if existing and existing["sha256"] == sha256 and not existing["processing_error"]:
            connection.execute(
                """
                UPDATE posters
                SET file_name = ?, source_path = ?, is_archived = 0
                WHERE id = ?
                """,
                (file_name, source_path, existing["id"]),
            )
            print(f"لم يتغير محتوى الصورة؛ تم الاحتفاظ بالسجل: {file_name}")
            return None

    processed_image = _preprocess_image(image)
    return _extract_and_save(processed_image, file_name, source_path, sha256)


def _find_existing_record(
    connection: sqlite3.Connection,
    file_name: str,
    source_path: str,
    sha256: str,
) -> Optional[sqlite3.Row]:
    connection.row_factory = sqlite3.Row
    return connection.execute(
        """
        SELECT *
        FROM posters
        WHERE file_name = ?
           OR source_path = ?
           OR (? != '' AND sha256 = ?)
        ORDER BY CASE
            WHEN source_path = ? THEN 0
            WHEN file_name = ? THEN 1
            ELSE 2
        END
        LIMIT 1
        """,
        (file_name, source_path, sha256, sha256, source_path, file_name),
    ).fetchone()


def process_poster(image_path: str) -> Optional[Dict[str, Any]]:
    path = Path(image_path)
    if not path.is_file():
        raise FileNotFoundError(f"الصورة غير موجودة: {path}")

    sha256 = _file_sha256(path)
    with Image.open(path) as source:
        image = source.copy()
    return _store_poster(image, path.name, str(path.resolve()), sha256)


def _extract_and_save(
    image: Image.Image,
    file_name: str,
    source_path: str,
    sha256: str,
) -> Dict[str, Any]:
    prompt = (
        "اقرأ محتوى هذا البوستر بدقة، سواء كان النص بالعربية أو الإنجليزية. "
        "أعد كائن JSON فقط، دون Markdown أو نص إضافي، بالمفاتيح التالية: "
        "department, title, summary, full_text, keywords. "
        "اجعل القيم النصية بالعربية عند ملاءمة ذلك، وانقل النص الظاهر في "
        "full_text كما هو قدر الإمكان. يجب أن تكون keywords قائمة من الكلمات."
    )
    response = _get_client().models.generate_content(
        model="gemini-2.5-flash",
        contents=[prompt, image],
        config={
            "response_mime_type": "application/json",
            "response_schema": {
                "type": "OBJECT",
                "properties": {
                    "department": {"type": "STRING"},
                    "title": {"type": "STRING"},
                    "summary": {"type": "STRING"},
                    "full_text": {"type": "STRING"},
                    "keywords": {
                        "type": "ARRAY",
                        "items": {"type": "STRING"},
                    },
                },
                "required": list(FIELDS),
            },
        },
    )

    response_text = response.text
    if not response_text:
        raise ValueError(f"لم يُرجع Gemini محتوى للصورة: {file_name}")
    extracted = json.loads(response_text)
    if not isinstance(extracted, dict):
        raise ValueError(f"استجابة Gemini ليست كائن JSON: {file_name}")

    for field in FIELDS[:-1]:
        if not isinstance(extracted.get(field), str):
            raise ValueError(f"الحقل {field} غير صالح في استجابة {file_name}")
    keywords = extracted.get("keywords")
    if not isinstance(keywords, list) or not all(
        isinstance(keyword, str) for keyword in keywords
    ):
        raise ValueError(f"حقل keywords غير صالح في استجابة {file_name}")

    result: Dict[str, Any] = {
        "department": extracted["department"],
        "title": extracted["title"],
        "summary": extracted["summary"],
        "full_text": extracted["full_text"],
        "keywords": keywords,
    }
    with closing(sqlite3.connect(DATABASE_PATH)) as connection, connection:
        existing = _find_existing_record(connection, file_name, source_path, sha256)
        values = (
            file_name,
            result["department"],
            result["title"],
            result["summary"],
            result["full_text"],
            json.dumps(keywords, ensure_ascii=False),
            result["department"],
            source_path,
            sha256,
            int(_needs_review(result["full_text"])),
        )
        if existing:
            connection.execute(
                """
                UPDATE posters
                SET file_name = ?, department = ?, title = ?, summary = ?,
                    full_text = ?, keywords = ?, related_department = ?,
                    source_path = ?, sha256 = ?, needs_review = ?,
                    is_archived = 0, processing_error = ''
                WHERE id = ?
                """,
                values + (existing["id"],),
            )
        else:
            connection.execute(
                """
                INSERT INTO posters
                    (file_name, department, title, summary, full_text, keywords,
                     related_department, source_path, sha256, needs_review,
                     is_archived, manual_notes, processing_error)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, '', '')
                """,
                values,
            )
    print(f"تمت معالجة الصورة وحفظها: {file_name}")
    return result


def process_folder(
    folder_path: str = "posters_in",
    max_pages: int = 15,
) -> Dict[str, Any]:
    if max_pages < 1:
        raise ValueError("max_pages يجب أن يكون رقماً موجباً.")
    configure_logging()
    folder = Path(folder_path)
    if not folder.is_absolute():
        folder = BASE_DIR / folder
    if not folder.is_dir():
        raise FileNotFoundError(f"مجلد الصور غير موجود: {folder}")

    stats: Dict[str, Any] = {"successful": 0, "failed": []}
    LOGGER.info("بدء المعالجة: folder=%s max_pages=%s", folder, max_pages)

    image_paths = sorted(
        (
            path
            for path in folder.iterdir()
            if path.is_file()
            and path.suffix.lower() in SUPPORTED_EXTENSIONS - {".pdf"}
        ),
        key=lambda path: path.name.lower(),
    )
    for image_path in image_paths:
        try:
            process_poster(str(image_path))
            stats["successful"] += 1
        except Exception as error:
            _record_batch_failure(
                image_path.name,
                str(image_path.resolve()),
                _safe_file_sha256(image_path),
                error,
                stats,
            )

    pdf_paths = sorted(
        (path for path in folder.iterdir() if path.is_file() and path.suffix.lower() == ".pdf"),
        key=lambda path: path.name.lower(),
    )
    for pdf_path in pdf_paths:
        _process_pdf(pdf_path, max_pages, stats)

    failed_files = stats["failed"]
    LOGGER.info(
        "انتهت المعالجة: successful=%d failed=%d failed_files=%s",
        stats["successful"],
        len(failed_files),
        ", ".join(failed_files) if failed_files else "-",
    )
    print(
        f"ملخص الدفعة: ناجح {stats['successful']}، "
        f"متعثر {len(failed_files)}."
    )
    return stats


def _safe_file_sha256(path: Path) -> str:
    try:
        return _file_sha256(path)
    except OSError:
        return ""


def _record_batch_failure(
    file_name: str,
    source_path: str,
    sha256: str,
    error: Exception,
    stats: Dict[str, Any],
) -> None:
    stats["failed"].append(file_name)
    LOGGER.error(
        "تعذّرت معالجة %s: %s",
        file_name,
        error,
        exc_info=(type(error), error, error.__traceback__),
    )
    print(f"تعذّرت معالجة {file_name}: {error}")
    try:
        _record_failure(file_name, source_path, sha256, str(error))
    except Exception:
        LOGGER.exception("تعذّر حفظ سجل الفشل في قاعدة البيانات: %s", file_name)


def _record_failure(
    file_name: str,
    source_path: str,
    sha256: str,
    error_message: str,
) -> None:
    with closing(sqlite3.connect(DATABASE_PATH)) as connection, connection:
        existing = _find_existing_record(connection, file_name, source_path, sha256)
        if existing:
            connection.execute(
                """
                UPDATE posters
                SET needs_review = 1, processing_error = ?, is_archived = 0,
                    sha256 = CASE WHEN sha256 = '' THEN ? ELSE sha256 END
                WHERE id = ?
                """,
                (error_message[:2000], sha256, existing["id"]),
            )
        else:
            connection.execute(
                """
                INSERT INTO posters
                    (file_name, department, title, summary, full_text, keywords,
                     related_department, source_path, needs_review, sha256,
                     is_archived, manual_notes, processing_error)
                VALUES (?, '', '', '', '', '[]', '', ?, 1, ?, 0, '', ?)
                """,
                (file_name, source_path, sha256, error_message[:2000]),
            )


def _process_pdf(
    pdf_path: Path,
    max_pages: int,
    stats: Dict[str, Any],
) -> None:
    source_path = str(pdf_path.resolve())
    try:
        pdf_sha256 = _file_sha256(pdf_path)
    except OSError as error:
        _record_batch_failure(
            f"{pdf_path.name}#page=1",
            f"{source_path}#page=1",
            "",
            error,
            stats,
        )
        return

    try:
        import pymupdf as fitz
    except ImportError:
        _record_batch_failure(
            f"{pdf_path.name}#page=1",
            f"{source_path}#page=1",
            pdf_sha256,
            RuntimeError(
                "PyMuPDF غير مثبت؛ ثبّته بالأمر: "
                "python -m pip install pymupdf"
            ),
            stats,
        )
        return

    try:
        document = fitz.open(pdf_path)
    except Exception as error:
        _record_batch_failure(
            f"{pdf_path.name}#page=1",
            f"{source_path}#page=1",
            pdf_sha256,
            error,
            stats,
        )
        return

    with document, TemporaryDirectory(prefix="poster_pdf_") as temporary_folder:
        if len(document) == 0:
            _record_batch_failure(
                f"{pdf_path.name}#page=1",
                f"{source_path}#page=1",
                pdf_sha256,
                ValueError("ملف PDF لا يحتوي على صفحات."),
                stats,
            )
            return
        page_count = min(len(document), max_pages)
        if len(document) > max_pages:
            message = (
                f"تم تحديد معالجة {max_pages} صفحة من أصل {len(document)} "
                f"في {pdf_path.name}."
            )
            LOGGER.warning(message)
            print(message)
        for page_index in range(page_count):
            page_number = page_index + 1
            file_name = f"{pdf_path.name}#page={page_number}"
            page_source_path = f"{source_path}#page={page_number}"
            page_sha256 = ""
            try:
                page = document.load_page(page_index)
                page_size = max(float(page.rect.width), float(page.rect.height))
                if page_size <= 0:
                    raise ValueError(f"أبعاد صفحة PDF غير صالحة: {file_name}")
                scale = min(2.0, 2400 / page_size)
                pixmap = page.get_pixmap(
                    matrix=fitz.Matrix(scale, scale),
                    alpha=False,
                )
                page_sha256 = hashlib.sha256(
                    f"{pixmap.width}x{pixmap.height}:".encode("ascii")
                    + pixmap.samples
                ).hexdigest()
                temporary_image = Path(temporary_folder) / f"page_{page_number}.png"
                pixmap.save(temporary_image)
                with Image.open(temporary_image) as source:
                    image = source.copy()
                _store_poster(
                    image,
                    file_name,
                    page_source_path,
                    page_sha256,
                )
            except Exception as error:
                _record_batch_failure(
                    file_name,
                    page_source_path,
                    page_sha256 or f"{pdf_sha256}:page:{page_number}",
                    error,
                    stats,
                )
            else:
                stats["successful"] += 1


def sync_archive(folder_path: str = "posters_in") -> int:
    folder = Path(folder_path)
    if not folder.is_absolute():
        folder = BASE_DIR / folder
    if not folder.is_dir():
        raise FileNotFoundError(f"مجلد الصور غير موجود: {folder}")

    active_paths = {
        os.path.normcase(os.path.abspath(path))
        for path in folder.iterdir()
        if path.is_file() and path.suffix.lower() in SUPPORTED_EXTENSIONS
    }
    active_names = {
        path.name.casefold()
        for path in folder.iterdir()
        if path.is_file() and path.suffix.lower() in SUPPORTED_EXTENSIONS
    }
    changed = 0
    with closing(sqlite3.connect(DATABASE_PATH)) as connection, connection:
        rows = connection.execute(
            "SELECT id, file_name, source_path, is_archived FROM posters"
        ).fetchall()
        for row_id, file_name, source_path, is_archived in rows:
            path = source_path.split("#page=", 1)[0] if source_path else ""
            if path:
                exists = os.path.normcase(os.path.abspath(path)) in active_paths
            else:
                stored_name = file_name.split("#page=", 1)[0].casefold()
                exists = stored_name in active_names
            target_archived = 0 if exists else 1
            if is_archived != target_archived:
                connection.execute(
                    "UPDATE posters SET is_archived = ? WHERE id = ?",
                    (target_archived, row_id),
                )
                changed += 1

    LOGGER.info(
        "اكتملت مزامنة الأرشيف: changed=%d active_files=%d",
        changed,
        len(active_paths),
    )
    print(f"تم تحديث حالة الأرشفة لـ {changed} سجل.")
    return changed


def verify_database() -> Dict[str, int]:
    with closing(sqlite3.connect(DATABASE_PATH)) as connection, connection:
        row = connection.execute(
            """
            SELECT COUNT(*),
                   COALESCE(SUM(is_archived = 0), 0),
                   COALESCE(SUM(is_archived = 1), 0),
                   COALESCE(SUM(needs_review = 1), 0),
                   COALESCE(SUM(TRIM(COALESCE(full_text, '')) = ''), 0)
            FROM posters
            """
        ).fetchone()
    report = {
        "total": row[0],
        "active": row[1],
        "archived": row[2],
        "needs_review": row[3],
        "empty_text": row[4],
    }
    print(
        "فحص قاعدة البيانات: "
        f"الإجمالي {report['total']}، النشط {report['active']}، "
        f"المؤرشف {report['archived']}، يحتاج مراجعة {report['needs_review']}، "
        f"فارغ النص {report['empty_text']}."
    )
    LOGGER.info("فحص قاعدة البيانات: %s", report)
    return report


def search_posters(query: str) -> List[Dict[str, Any]]:
    query = query.strip()
    if not query:
        return []

    escaped_query = query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    pattern = f"%{escaped_query}%"
    with closing(sqlite3.connect(DATABASE_PATH)) as connection, connection:
        connection.row_factory = sqlite3.Row
        rows = []
        if _FTS5_AVAILABLE:
            fts_query = " AND ".join(
                '"' + token.replace('"', '""') + '"'
                for token in query.split()
            )
            try:
                rows = connection.execute(
                    """
                    SELECT posters.id, posters.file_name, posters.department,
                           posters.title, posters.summary, posters.full_text,
                           posters.keywords, posters.created_at,
                           posters.related_department, posters.source_path,
                           posters.needs_review
                    FROM posters_fts
                    JOIN posters ON posters.id = posters_fts.rowid
                    WHERE posters_fts MATCH ?
                    ORDER BY bm25(posters_fts, 6.0, 3.0, 1.0, 2.0),
                             posters.created_at DESC
                    """,
                    (fts_query,),
                ).fetchall()
            except sqlite3.OperationalError as error:
                if "fts5" not in str(error).lower() and "syntax" not in str(error).lower():
                    raise
        if not rows:
            rows = connection.execute(
                """
                SELECT id, file_name, department, title, summary, full_text, keywords,
                       created_at, related_department, source_path, needs_review
                FROM posters
                WHERE title LIKE ? ESCAPE '\\'
                   OR department LIKE ? ESCAPE '\\'
                   OR full_text LIKE ? ESCAPE '\\'
                   OR keywords LIKE ? ESCAPE '\\'
                ORDER BY created_at DESC, id DESC
                """,
                (pattern, pattern, pattern, pattern),
            ).fetchall()
    return [dict(row) for row in rows]


def _print_results(results: List[Dict[str, Any]]) -> None:
    if not results:
        print("لا توجد نتائج مطابقة.")
        return

    print(f"عدد النتائج: {len(results)}")
    for result in results:
        keywords = json.loads(result["keywords"])
        print("-" * 60)
        print(f"العنوان: {result['title']}")
        print(f"القسم: {result['department']}")
        print(f"القسم المرتبط: {result['related_department']}")
        if result["needs_review"]:
            print("الحالة: يحتاج إلى مراجعة (النص قصير أو محتمل التشويش)")
        print(f"الملخص: {result['summary']}")
        print(f"الكلمات المفتاحية: {', '.join(keywords)}")
        print(f"اسم الملف: {result['file_name']}")
        print(f"المصدر: {result['source_path']}")
        print(f"النص الكامل:\n{result['full_text']}")


def main() -> None:
    if hasattr(sys.stdin, "reconfigure"):
        sys.stdin.reconfigure(encoding="utf-8")
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    parser = argparse.ArgumentParser(description="معالجة البوسترات والبحث فيها.")
    parser.add_argument(
        "--verify",
        action="store_true",
        help="عرض ملخص صحة قاعدة البيانات والخروج.",
    )
    parser.add_argument(
        "--sync-archive",
        action="store_true",
        help="أرشفة سجلات الملفات غير الموجودة في posters_in دون حذفها.",
    )
    parser.add_argument(
        "--max-pages",
        type=int,
        default=15,
        help="الحد الأقصى لصفحات كل PDF (الافتراضي: 15).",
    )
    args = parser.parse_args()
    if args.max_pages < 1:
        parser.error("--max-pages يجب أن يكون رقماً موجباً.")

    configure_logging()
    try:
        create_database()
    except Exception:
        LOGGER.exception("تعذّر تجهيز قاعدة البيانات.")
        raise
    if args.verify:
        verify_database()
        return

    process_folder(max_pages=args.max_pages)
    if args.sync_archive:
        sync_archive()
    print("\nاكتب كلمة أو عبارة للبحث، أو اضغط Enter للخروج.")
    while True:
        try:
            query = input("\nبحث: ").strip()
        except EOFError:
            break
        if not query:
            break
        _print_results(search_posters(query))


if __name__ == "__main__":
    main()
