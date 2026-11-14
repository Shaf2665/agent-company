import os
import asyncio
import hashlib
import logging
import mimetypes
import requests

log = logging.getLogger("agentos.storage")
STORAGE_BASE = (os.environ.get("INTEGRATION_PROXY_URL") or "").strip() or "https://integrations.emergentagent.com"
STORAGE_URL = STORAGE_BASE.rstrip("/") + "/objstore/api/v1/storage"
APP_NAME = "agentos"
TEXT_EXT = {"md", "txt", "py", "js", "jsx", "ts", "tsx", "json", "yaml", "yml", "toml", "html", "css", "csv", "sql", "sh", "env", "xml", "java", "go", "rs", "rb", "php", "c", "cpp", "h"}
storage_key = None


def _local(path):
    """Without an Emergent key, files live in a local folder (AGENTOS_DATA_DIR, else ~/.agentos/files)."""
    if os.environ.get("EMERGENT_LLM_KEY"):
        return None
    root = os.path.realpath(os.environ.get("AGENTOS_DATA_DIR") or os.path.join(os.path.expanduser("~"), ".agentos", "files"))
    full = os.path.realpath(os.path.join(root, path))
    if not full.startswith(root + os.sep):
        raise ValueError("Invalid storage path")
    return full


def init_storage(force=False):
    global storage_key
    if not os.environ.get("EMERGENT_LLM_KEY"):
        return None
    if storage_key and not force:
        return storage_key
    r = requests.post(f"{STORAGE_URL}/init", json={"emergent_key": os.environ["EMERGENT_LLM_KEY"]}, timeout=30)
    r.raise_for_status()
    storage_key = r.json()["storage_key"]
    return storage_key


def _put(path, data, ctype):
    full = _local(path)
    if full:
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "wb") as fh:
            fh.write(data)
        return {"path": path, "size": len(data)}
    for attempt in range(2):
        r = requests.put(f"{STORAGE_URL}/objects/{path}", headers={"X-Storage-Key": init_storage(force=attempt > 0), "Content-Type": ctype},
                         data=data, timeout=120)
        if r.status_code == 404 and attempt == 0:
            continue
        r.raise_for_status()
        return r.json()


def _get(path):
    full = _local(path)
    if full:
        with open(full, "rb") as fh:
            return fh.read(), mimetypes.guess_type(full)[0] or "application/octet-stream"
    for attempt in range(2):
        r = requests.get(f"{STORAGE_URL}/objects/{path}", headers={"X-Storage-Key": init_storage(force=attempt > 0)}, timeout=60)
        if r.status_code == 404 and attempt == 0:
            continue
        r.raise_for_status()
        return r.content, r.headers.get("Content-Type", "application/octet-stream")


async def put_object(path, data, ctype):
    return await asyncio.to_thread(_put, path, data, ctype)


async def get_object(path):
    return await asyncio.to_thread(_get, path)


def is_text(name):
    return name.rsplit(".", 1)[-1].lower() in TEXT_EXT if "." in name else False


def norm_folder(folder):
    f = "/" + "/".join(p for p in (folder or "").replace("\\", "/").split("/") if p and p != "..")
    return f if f != "/" else "/"


async def save_file(db, project_id, folder, name, data, ctype, by, message=None, uid=None, iso=None):
    """Stores a file version in object storage, records it in Mongo and appends a commit to the project history."""
    folder = norm_folder(folder)
    prev = await db.files.find_one({"project_id": project_id, "folder": folder, "name": name, "is_deleted": False}, {"_id": 0})
    version = (prev["version"] + 1) if prev else 1
    fid = prev["id"] if prev else uid()
    ext = name.rsplit(".", 1)[-1] if "." in name else "bin"
    res = await put_object(f"{APP_NAME}/projects/{project_id}/{fid}/v{version}.{ext}", data, ctype)
    sha = hashlib.sha1(data + str(version).encode()).hexdigest()
    version_doc = {"version": version, "storage_path": res["path"], "size": res.get("size", len(data)), "by": by, "at": iso(), "sha": sha[:7]}
    preview = data[:12000].decode("utf-8", "ignore") if is_text(name) else ""
    if prev:
        await db.files.update_one({"id": fid}, {"$set": {"version": version, "storage_path": res["path"], "size": version_doc["size"],
                                                         "content_type": ctype, "text_preview": preview, "updated_at": iso(), "updated_by": by},
                                                "$push": {"versions": version_doc}})
    else:
        await db.files.insert_one({"id": fid, "project_id": project_id, "folder": folder, "name": name, "content_type": ctype,
                                   "storage_path": res["path"], "size": version_doc["size"], "version": 1, "versions": [version_doc],
                                   "text_preview": preview, "is_deleted": False, "created_at": iso(), "updated_at": iso(),
                                   "updated_by": by})
    await db.commits.insert_one({"id": uid(), "project_id": project_id, "sha": sha[:7], "author": by,
                                 "message": message or f"{'Update' if prev else 'Add'} {folder.rstrip('/')}/{name}",
                                 "files": [{"path": f"{folder.rstrip('/')}/{name}", "version": version, "change": "modified" if prev else "added"}],
                                 "created_at": iso()})
    await db.projects.update_one({"id": project_id}, {"$set": {"graph_dirty": True}})  # the project map is rebuilt in the background
    return fid, version
