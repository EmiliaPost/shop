import json
import os
import re
import urllib.parse
import urllib.request

# ========= НАСТРОЙКИ =========
VK_GROUPS = [
    "https://vk.ru/club100371397",
    "https://vk.ru/club244605050",
]
REQUIRED_HASHTAG = "#товар"
CATEGORY_HASHTAGS = (
    "#уральскаяроспись",
    "#натюрмортнаяживопись",
    "#авторскаяроспись",
)
MAX_POSTS_PER_GROUP = 200
# =============================

HASHTAG_RE = re.compile(r"(?<![A-Za-zА-Яа-яЁё0-9_/])#[A-Za-zА-Яа-яЁё0-9_]+")


def resolve_group(group_str):
    s = group_str.strip().split("?")[0]
    s = re.sub(r"^https?://(m\.)?(vk\.com|vk\.ru)/", "", s).strip("/")
    if re.fullmatch(r"-\d+", s):
        return {"owner_id": s}
    m = re.fullmatch(r"(?:club|public|event)(\d+)", s)
    if m:
        return {"owner_id": f"-{m.group(1)}"}
    return {"domain": s}


def vk_get(method, params, token):
    params = dict(params)
    params["v"] = "5.199"
    url = f"https://api.vk.com/method/{method}?{urllib.parse.urlencode(params)}"
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"})
    with urllib.request.urlopen(req, timeout=25) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    if "error" in data:
        err = data["error"]
        raise RuntimeError(f"VK API Error {err.get('error_code')}: {err.get('error_msg')}")
    return data["response"]


def fetch_group_posts(token, group_str):
    base_params = resolve_group(group_str)
    all_posts = []
    offset = 0
    while offset < MAX_POSTS_PER_GROUP:
        params = dict(base_params)
        params.update({"count": 100, "offset": offset, "filter": "owner"})
        resp = vk_get("wall.get", params, token)
        items = resp.get("items", [])
        if not items:
            break
        all_posts.extend(items)
        if len(items) < 100 or len(all_posts) >= resp.get("count", 0):
            break
        offset += 100
    return all_posts


def is_price_line(line):
    if re.search(r"(?i)\bцена\b", line):
        return True
    if re.search(r"\d[\d\s]*\s*(?:₽|руб\.?|р\.?)(?=\s|$|[.,!?;:])", line, re.IGNORECASE):
        return True
    return False


def parse_price(line):
    m = re.search(r"(\d[\d\s]{0,12}\d|\d)", line)
    if m:
        num = int(re.sub(r"\s+", "", m.group(1)))
        return num, f"{num:,}".replace(",", " ") + " ₽"
    cleaned = re.sub(r"(?i)^цена\s*[:\-–—]?\s*", "", line).strip()
    return None, cleaned or "Уточняйте"


def extract_photos(post):
    urls = []
    attachments = post.get("attachments", [])
    if not attachments and post.get("copy_history"):
        attachments = post["copy_history"][0].get("attachments", [])

    for att in attachments:
        if att.get("type") == "photo":
            photo = att["photo"]
            orig = photo.get("orig_photo", {}).get("url")
            if orig:
                urls.append(orig)
            elif photo.get("sizes"):
                best = max(photo["sizes"], key=lambda s: s.get("width", 0) * s.get("height", 0))
                urls.append(best["url"])
        elif att.get("type") == "market":
            thumb = att["market"].get("thumb_photo")
            if thumb:
                urls.append(thumb)
    return urls


def parse_post(post):
    text = post.get("text", "")
    hashtags = HASHTAG_RE.findall(text)
    if REQUIRED_HASHTAG.lower() not in [h.lower() for h in hashtags]:
        return None

    other_tags = [h for h in hashtags if h.lower() != REQUIRED_HASHTAG.lower()]
    # Ставим хештег категории первым, если он указан
    other_tags.sort(key=lambda h: 0 if h.lower() in CATEGORY_HASHTAGS else 1)
    categories = [h.lstrip("#").capitalize() for h in other_tags]

    market_att = next((a["market"] for a in post.get("attachments", []) if a.get("type") == "market"), None)
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]

    title = ""
    price_num = None
    price_text = "Уточняйте"
    desc_lines = []

    for ln in lines:
        clean_ln = HASHTAG_RE.sub("", ln).strip()
        if not clean_ln:
            continue
        if not title and not is_price_line(clean_ln):
            title = re.sub(r"(?i)^название\s*[:\-–—]?\s*", "", clean_ln).strip()
        elif price_num is None and is_price_line(clean_ln):
            price_num, price_text = parse_price(clean_ln)
        else:
            desc_lines.append(clean_ln)

    if not title and market_att:
        title = market_att.get("title", "Без названия")
    if price_num is None and market_att and "price" in market_att:
        price_text = market_att["price"].get("text", price_text)
        try:
            price_num = int(market_att["price"]["amount"]) // 100
        except (KeyError, ValueError, TypeError):
            pass
    if not desc_lines and market_att and market_att.get("description"):
        desc_lines.append(market_att["description"].strip())

    return {
        "id": f"{post['owner_id']}_{post['id']}",
        "title": title or "Товар без названия",
        "price_num": price_num,
        "price_text": price_text,
        "description": "\n".join(desc_lines),
        "categories": categories,
        "photos": extract_photos(post),
        "post_url": f"https://vk.com/wall{post['owner_id']}_{post['id']}",
        "date": post.get("date", 0),
    }


def main():
    token = os.environ["VK_TOKEN"]
    products = []
    seen_ids = set()
    total_posts = 0

    for group_str in VK_GROUPS:
        if not group_str.strip() or "ПЕРВАЯ_ГРУППА" in group_str or "ВТОРАЯ_ГРУППА" in group_str:
            continue
        try:
            posts = fetch_group_posts(token, group_str)
            total_posts += len(posts)
            for post in posts:
                item = parse_post(post)
                if item and item["id"] not in seen_ids:
                    seen_ids.add(item["id"])
                    products.append(item)
            print(f"Группа {group_str}: постов {len(posts)}")
        except Exception as e:
            print(f"Ошибка при чтении {group_str}: {e}")

    products.sort(key=lambda x: x.get("date", 0), reverse=True)

    with open("products.json", "w", encoding="utf-8") as f:
        json.dump(products, f, ensure_ascii=False, indent=2)

    print(f"Всего постов проверено: {total_posts}, итого товаров в products.json: {len(products)}")


if __name__ == "__main__":
    main()
