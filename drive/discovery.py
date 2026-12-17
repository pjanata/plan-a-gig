import re
from datetime import date

FOLDER_MIME_TYPE = "application/vnd.google-apps.folder"
YEAR_PATTERN = re.compile(r"[0-9]{4}\Z")
ID_PATTERN = re.compile(r"[A-Za-z0-9_-]+\Z")


class DiscoveryError(Exception):
    pass


def infer_session_date(name, year):
    iso = re.match(r"^(\d{4})-(\d{1,2})-(\d{1,2})(?!\d)", name)
    separated = re.match(r"^(\d{1,2})-(\d{1,2})-(\d{4}|\d{2})(?!\d)", name)
    compact = re.match(r"^(\d{7,8})(?!\d)", name)

    if iso:
        candidates = [tuple(map(int, iso.groups()))]
    elif separated:
        month, day, raw_year = separated.groups()
        parsed_year = int(raw_year)
        if len(raw_year) == 2:
            parsed_year += (int(year) // 100) * 100
        candidates = [(parsed_year, int(month), int(day))]
    elif compact:
        digits = compact.group(1)
        parsed_year = int(digits[-4:])
        if len(digits) == 8:
            candidates = [(parsed_year, int(digits[:2]), int(digits[2:4]))]
        else:
            candidates = [
                (parsed_year, int(digits[:1]), int(digits[1:3])),
                (parsed_year, int(digits[:2]), int(digits[2:3])),
            ]
    else:
        return None, "unrecognized date"

    valid_dates = set()
    for parts in candidates:
        try:
            valid_dates.add(date(*parts))
        except ValueError:
            continue
    if not valid_dates:
        return None, "invalid date"
    if len(valid_dates) > 1:
        return None, "ambiguous date"
    result = valid_dates.pop()
    issue = "date year differs from parent folder" if result.year != int(year) else None
    return result.isoformat(), issue


def list_children(service, parent_id, progress=None):
    if not ID_PATTERN.fullmatch(parent_id):
        raise DiscoveryError("Drive returned an invalid folder ID.")
    token = None
    items = []
    while True:
        if progress is not None:
            progress()
        response = service.files().list(
            q=f"'{parent_id}' in parents and trashed = false",
            fields="nextPageToken,incompleteSearch,files(id,name,mimeType)",
            pageSize=1000,
            pageToken=token,
            supportsAllDrives=True,
            includeItemsFromAllDrives=True,
        ).execute(num_retries=2)
        if response.get("incompleteSearch"):
            raise DiscoveryError("Google Drive returned an incomplete search.")
        items.extend(response.get("files", []))
        token = response.get("nextPageToken")
        if not token:
            return sorted(items, key=lambda item: (item["name"].casefold(), item["id"]))


def discover(service, root_id, progress=None):
    if not ID_PATTERN.fullmatch(root_id):
        raise DiscoveryError("The root folder ID is invalid.")
    if progress is not None:
        progress()
    root = service.files().get(
        fileId=root_id,
        fields="id,name,mimeType,trashed",
        supportsAllDrives=True,
    ).execute(num_retries=2)
    if root.get("mimeType") != FOLDER_MIME_TYPE or root.get("trashed"):
        raise DiscoveryError("The root ID must identify a non-trashed folder.")

    years = []
    for year_folder in list_children(service, root_id, progress):
        if year_folder["mimeType"] != FOLDER_MIME_TYPE or not YEAR_PATTERN.fullmatch(
            year_folder["name"]
        ):
            continue
        sessions = []
        for folder in list_children(service, year_folder["id"], progress):
            if folder["mimeType"] != FOLDER_MIME_TYPE:
                continue
            session_date, issue = infer_session_date(folder["name"], year_folder["name"])
            children = list_children(service, folder["id"], progress)
            sessions.append(
                {
                    "id": folder["id"],
                    "name": folder["name"],
                    "date": session_date,
                    "date_issue": issue,
                    "files": [item for item in children if item["mimeType"] != FOLDER_MIME_TYPE],
                    "subfolders": [item for item in children if item["mimeType"] == FOLDER_MIME_TYPE],
                }
            )
        years.append({"id": year_folder["id"], "name": year_folder["name"], "sessions": sessions})
    return {"root": {"id": root["id"], "name": root["name"]}, "years": years}
