import os
import sys
import json
import time
import gzip
import argparse
import xml.etree.ElementTree as ET
from urllib.parse import urljoin, urlparse
import requests
from bs4 import BeautifulSoup
import urllib3

# Suppress SSL warnings for local / internal network setups
urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

# Custom User-Agent Header
USER_AGENT = "Mozilla/5.0 (compatible; Jstokerbot/2.1; +https://jstoker11tech19643.tailfaa9e1.ts.net/bot.html)"
HEADERS = {"User-Agent": USER_AGENT}
OUTPUT_FILE = r"D:\search\data.json"
CUE_FILE = r"D:\crawlcue.txt"

def clean_and_normalize_url(url):
    """Formats URL protocol and strips trailing slashes for duplicate checking."""
    url = url.strip()
    if not url.startswith(("http://", "https://")):
        url = "https://" + url
    
    # Strip trailing slash if it's not just the root domain
    if url.endswith("/") and len(url) > 8:
        url = url[:-1]
    return url

def extract_hostname(url_input):
    """Extracts the base domain/hostname from a URL or raw hostname input."""
    normalized = clean_and_normalize_url(url_input)
    return urlparse(normalized).netloc.lower()

def is_query_url(url):
    """Returns True if the URL contains query parameters (?) or search strings."""
    return "?" in url

def is_xml_url(url):
    """Checks whether a URL points directly to an XML or XML.GZ file."""
    parsed_path = urlparse(url).path.lower()
    return parsed_path.endswith(".xml") or parsed_path.endswith(".xml.gz") or parsed_path.endswith(".gz")

def is_html_or_php(url):
    """
    Checks if a URL points to an HTML/PHP/dynamic web page or a root directory.
    Rejects static asset files (.pdf, .png, .jpg, .css, .js, .zip, etc.).
    """
    path = urlparse(url).path.lower()
    
    # Root paths or directory paths without extensions
    if not path or path.endswith("/"):
        return True
    
    # Allowed explicit web extensions
    allowed_extensions = (".html", ".htm", ".php", ".cfm", ".asp", ".aspx", ".jsp")
    if path.endswith(allowed_extensions):
        return True
        
    # If the path has no dot extension (e.g., /about or /contact), treat as dynamic web page
    filename = os.path.basename(path)
    if "." not in filename:
        return True
        
    return False

def is_same_domain(target_url, base_domain):
    """Checks if a URL belongs to the exact same domain or subdomain."""
    target_domain = extract_hostname(target_url)
    return target_domain == base_domain.lower()

def make_request(url):
    """Sends an HTTP GET request with rate limiting delay, SSL bypass, and fallback."""
    target_url = clean_and_normalize_url(url)
    
    time.sleep(0.5)
    
    try:
        response = requests.get(target_url, headers=HEADERS, timeout=10, verify=False)
        if response.status_code != 200:
            print(f"[HTTP ERROR] Status Code {response.status_code} for URL: {target_url}")
            return None
        return response
    except requests.RequestException:
        if target_url.startswith("https://") and not url.startswith("https://"):
            fallback_url = "http://" + target_url[8:]
            try:
                time.sleep(0.5)
                response = requests.get(fallback_url, headers=HEADERS, timeout=10, verify=False)
                if response.status_code == 200:
                    return response
                print(f"[HTTP ERROR] Status Code {response.status_code} for URL: {fallback_url}")
            except requests.RequestException as e:
                print(f"[REQUEST FAILED] Exception encountered for {fallback_url}: {e}")
                return None
        print(f"[REQUEST FAILED] Could not reach {target_url}")
        return None

def fetch_robots_allowed_urls(domain_url, base_domain, domain_only=False, html_php_only=False):
    """Parses robots.txt and extracts explicit 'Allow:' directives to crawl."""
    robots_url = urljoin(domain_url, "/robots.txt")
    print(f"--> Checking robots.txt at {robots_url}...")
    res = make_request(robots_url)
    allowed_urls = []

    if res:
        print("[SUCCESS] robots.txt found.")
        for line in res.text.splitlines():
            line = line.strip()
            if line.lower().startswith("allow:"):
                parts = line.split(":", 1)
                if len(parts) > 1:
                    path = parts[1].strip()
                    if path and not path.endswith("*"):
                        full_url = urljoin(domain_url, path)
                        
                        if is_xml_url(full_url) or is_query_url(full_url):
                            continue
                            
                        if domain_only and not is_same_domain(full_url, base_domain):
                            continue

                        if html_php_only and not is_html_or_php(full_url):
                            continue

                        allowed_urls.append(clean_and_normalize_url(full_url))

    return allowed_urls

def fetch_sitemap_urls(domain_url, base_domain, domain_only=False, html_php_only=False):
    """Attempts to find and parse sitemap.xml or sitemap.xml.gz for page URLs."""
    sitemap_targets = ["/sitemap.xml", "/sitemap.xml.gz"]
    urls = []

    for target in sitemap_targets:
        sitemap_url = urljoin(domain_url, target)
        print(f"--> Checking sitemap at {sitemap_url}...")
        res = make_request(sitemap_url)

        if res:
            try:
                content = res.content
                if sitemap_url.endswith(".gz") or content.startswith(b'\x1f\x8b'):
                    try:
                        content = gzip.decompress(content)
                    except Exception as gz_err:
                        print(f"[GZIP ERROR] Failed to decompress gzip sitemap: {gz_err}")
                        continue

                root = ET.fromstring(content)
                namespaces = {'ns': 'http://www.sitemaps.org/schemas/sitemap/0.9'}
                
                for loc in root.findall('.//ns:loc', namespaces):
                    if loc.text:
                        urls.append(clean_and_normalize_url(loc.text.strip()))
                
                if not urls:
                    for loc in root.findall('.//loc'):
                        if loc.text:
                            urls.append(clean_and_normalize_url(loc.text.strip()))
                
                if urls:
                    break
            except ET.ParseError as e:
                print(f"[PARSE ERROR] Failed to parse sitemap XML: {e}")

    filtered_urls = []
    for u in urls:
        if is_xml_url(u) or is_query_url(u):
            continue
        if domain_only and not is_same_domain(u, base_domain):
            continue
        if html_php_only and not is_html_or_php(u):
            continue
        filtered_urls.append(u)

    return filtered_urls

def extract_links_from_page(soup, base_url, base_domain, domain_only=False, html_php_only=False):
    """Extracts webpage links from standard HTML <a> anchor tags."""
    found_links = set()

    for a_tag in soup.find_all("a", href=True):
        href = a_tag["href"].strip()
        full_url = urljoin(base_url, href)
        parsed = urlparse(full_url)

        if is_query_url(full_url):
            continue

        if parsed.scheme in ["http", "https"]:
            if domain_only and not is_same_domain(full_url, base_domain):
                continue

            if html_php_only and not is_html_or_php(full_url):
                continue
            
            if not is_xml_url(full_url) and not full_url.endswith((".pdf", ".jpg", ".png", ".css", ".js", ".zip")):
                clean_url = clean_and_normalize_url(full_url.split("#")[0])
                found_links.add(clean_url)

    return list(found_links)

def extract_metadata(url, base_domain, domain_only=False, html_php_only=False):
    """Crawls a target web page and retrieves its title, meta description, and internal links."""
    if is_query_url(url):
        print(f"[SKIP] Ignoring query URL: {url}")
        return None, []

    if is_xml_url(url):
        print(f"[SKIP] Ignoring XML URL: {url}")
        return None, []

    if domain_only and not is_same_domain(url, base_domain):
        print(f"[SKIP] Ignoring external URL: {url}")
        return None, []

    if html_php_only and not is_html_or_php(url):
        print(f"[SKIP] Not HTML/PHP file: {url}")
        return None, []

    target_url = clean_and_normalize_url(url)
    print(f"--> Crawling page: {target_url}")
    res = make_request(target_url)
    if not res:
        return None, []

    content_type = res.headers.get("Content-Type", "").lower()
    if "xml" in content_type:
        print(f"[SKIP] Content-Type is XML, skipping: {target_url}")
        return None, []

    soup = BeautifulSoup(res.content, "html.parser")
    
    title_tag = soup.find("title")
    title = title_tag.get_text(strip=True) if title_tag else "No Title"

    desc = ""
    meta_desc = soup.find("meta", attrs={"name": "description"}) or \
                soup.find("meta", attrs={"property": "og:description"})
    
    if meta_desc and meta_desc.get("content"):
        desc = meta_desc["content"].strip()
    else:
        desc = "No description available."

    discovered_links = extract_links_from_page(soup, res.url, base_domain, domain_only, html_php_only)

    record = {
        "title": title,
        "desc": desc,
        "url": clean_and_normalize_url(res.url)
    }

    return record, discovered_links

def save_to_json(new_entries, filepath):
    """Appends new indexing records to D:\\search\\data.json."""
    os.makedirs(os.path.dirname(filepath), exist_ok=True)

    data = []
    if os.path.exists(filepath):
        try:
            with open(filepath, "r", encoding="utf-8") as f:
                data = json.load(f)
        except json.JSONDecodeError:
            print(f"[WARNING] Existing JSON file at {filepath} was invalid. Resetting structure.")

    existing_urls = {clean_and_normalize_url(item.get("url", "")) for item in data}
    added_count = 0

    for entry in new_entries:
        if not entry:
            continue
        
        entry_url = clean_and_normalize_url(entry["url"])
        
        if entry_url not in existing_urls and not is_query_url(entry_url) and not is_xml_url(entry_url):
            data.append(entry)
            existing_urls.add(entry_url)
            added_count += 1

    with open(filepath, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=4, ensure_ascii=False)

    print(f"[DONE] Successfully added {added_count} new item(s) to {filepath}.")

def deindex_hostname(target_input, filepath):
    """De-indexes all entries belonging to a specified hostname/domain."""
    if not os.path.exists(filepath):
        print(f"[ERROR] Index file not found at {filepath}.")
        return

    target_host = extract_hostname(target_input)
    print(f"--> De-indexing all entries for hostname: {target_host}")

    try:
        with open(filepath, "r", encoding="utf-8") as f:
            data = json.load(f)
    except json.JSONDecodeError:
        print(f"[ERROR] Invalid JSON file at {filepath}.")
        return

    original_count = len(data)
    filtered_data = [
        item for item in data 
        if extract_hostname(item.get("url", "")) != target_host
    ]
    removed_count = original_count - len(filtered_data)

    with open(filepath, "w", encoding="utf-8") as f:
        json.dump(filtered_data, f, indent=4, ensure_ascii=False)

    print(f"[DE-INDEX DONE] Removed {removed_count} entry/entries belonging to '{target_host}'.")

def deindex_single_page(target_url, filepath):
    """De-indexes a single specific page URL."""
    if not os.path.exists(filepath):
        print(f"[ERROR] Index file not found at {filepath}.")
        return

    normalized_target = clean_and_normalize_url(target_url)
    print(f"--> De-indexing single page: {normalized_target}")

    try:
        with open(filepath, "r", encoding="utf-8") as f:
            data = json.load(f)
    except json.JSONDecodeError:
        print(f"[ERROR] Invalid JSON file at {filepath}.")
        return

    original_count = len(data)
    filtered_data = [
        item for item in data 
        if clean_and_normalize_url(item.get("url", "")) != normalized_target
    ]
    removed_count = original_count - len(filtered_data)

    with open(filepath, "w", encoding="utf-8") as f:
        json.dump(filtered_data, f, indent=4, ensure_ascii=False)

    print(f"[DE-INDEX DONE] Removed {removed_count} entry matching '{normalized_target}'.")

def index_single_page_only(target_url, html_php_only=False):
    """Indexes exactly one target URL without following discovery links."""
    clean_target = clean_and_normalize_url(target_url)
    base_domain = extract_hostname(clean_target)
    item, _ = extract_metadata(clean_target, base_domain, domain_only=False, html_php_only=html_php_only)
    if item:
        save_to_json([item], OUTPUT_FILE)
    else:
        print(f"[FAILED] Could not index requested single URL: {clean_target}")

def remove_domain_from_cue(cue_entry_line, cue_filepath):
    """Removes a processed domain or sub-URL entry from the crawlcue.txt file."""
    if not os.path.exists(cue_filepath):
        return

    with open(cue_filepath, "r", encoding="utf-8") as f:
        lines = f.readlines()

    target_norm = cue_entry_line.strip().lower()
    updated_lines = [
        line for line in lines 
        if line.strip().lower() != target_norm
    ]

    with open(cue_filepath, "w", encoding="utf-8") as f:
        f.writelines(updated_lines)

    print(f"[CUE UPDATED] Removed '{cue_entry_line.strip()}' from {cue_filepath}.")

def parse_line_tokens(raw_line, default_domain_only=False, default_ignore_sitemap=False, default_html_php_only=False):
    """
    Parses an inline line string from crawlcue.txt or interactive prompt.
    Extracts the URL/domain and evaluates any per-line double-dash flags.
    """
    tokens = raw_line.strip().split()
    target_str = ""
    flags = set()

    for token in tokens:
        if token.startswith("--") or token.startswith("-"):
            flags.add(token.lower())
        elif not target_str:
            target_str = token

    domain_only = default_domain_only or ("--o" in flags) or ("--only-domain" in flags) or ("--iso" in flags) or ("--isof" in flags)
    ignore_sitemap = default_ignore_sitemap or ("--is" in flags) or ("--ignore-sitemap" in flags) or ("--iso" in flags) or ("--isof" in flags)
    html_php_only = default_html_php_only or ("--f" in flags) or ("--html-php-only" in flags) or ("--isof" in flags)
    
    deindex_host = ("--dh" in flags) or ("--deindex-hostname" in flags)
    deindex_single = ("--ds" in flags) or ("--deindex-single" in flags) or ("--dp" in flags) or ("-dp" in flags)
    single_page = ("--s" in flags) or ("--single" in flags) or ("--ip" in flags) or ("-ip" in flags)

    return target_str, domain_only, ignore_sitemap, html_php_only, deindex_host, deindex_single, single_page

def crawl_domain(target_input, domain_only=False, ignore_sitemap=False, html_php_only=False):
    """Performs full site or sub-URL crawl for a given domain/URL string."""
    seed_url = clean_and_normalize_url(target_input)
    base_domain = extract_hostname(seed_url)

    if domain_only:
        print(f"[MODE] Restricted to domain only: {base_domain}")
    if html_php_only:
        print(f"[MODE] File filter enabled: indexing web pages only.")

    urls_to_crawl = [seed_url]

    robots_allowed = fetch_robots_allowed_urls(seed_url, base_domain, domain_only=domain_only, html_php_only=html_php_only)
    for r_url in robots_allowed:
        if r_url not in urls_to_crawl:
            urls_to_crawl.append(r_url)

    if ignore_sitemap:
        print("[INFO] Ignoring sitemap.xml as requested.")
    else:
        sitemap_urls = fetch_sitemap_urls(seed_url, base_domain, domain_only=domain_only, html_php_only=html_php_only)
        for s_url in sitemap_urls:
            if s_url not in urls_to_crawl:
                urls_to_crawl.append(s_url)

    crawled_urls = set()
    index_results = []

    while urls_to_crawl:
        current_url = urls_to_crawl.pop(0)

        if current_url in crawled_urls or is_query_url(current_url):
            continue

        crawled_urls.add(current_url)
        item, newly_discovered_links = extract_metadata(current_url, base_domain, domain_only=domain_only, html_php_only=html_php_only)

        if item:
            index_results.append(item)

        for link in newly_discovered_links:
            if link not in crawled_urls and link not in urls_to_crawl and not is_query_url(link):
                urls_to_crawl.append(link)

    if index_results:
        save_to_json(index_results, OUTPUT_FILE)

def process_target_entry(raw_line, default_domain_only=False, default_ignore_sitemap=False, default_html_php_only=False):
    """Dispatches a target line to the appropriate action (de-index or crawl)."""
    target_str, domain_only, ignore_sitemap, html_php_only, dh, ds, single_page = parse_line_tokens(
        raw_line, default_domain_only, default_ignore_sitemap, default_html_php_only
    )

    if not target_str:
        print(f"[WARNING] Skipping empty line: {raw_line}")
        return

    if dh:
        deindex_hostname(target_str, OUTPUT_FILE)
    elif ds:
        deindex_single_page(target_str, OUTPUT_FILE)
    elif single_page:
        index_single_page_only(target_str, html_php_only=html_php_only)
    else:
        crawl_domain(target_str, domain_only=domain_only, ignore_sitemap=ignore_sitemap, html_php_only=html_php_only)

def main():
    parser = argparse.ArgumentParser(
        description="Jstoker Search Engine Indexer Options:",
        formatter_class=argparse.RawTextHelpFormatter
    )
    parser.add_argument(
        "--whoami", 
        action="store_true", 
        help="does nothing useful"
    )
    parser.add_argument(
        "--usecue", 
        action="store_true", 
        help="Reads domain/sub-URL list from D:\\crawlcue.txt and removes each entry after indexing"
    )
    parser.add_argument(
        "-s", "-ip", "--single", "--ip", 
        action="store_true", 
        help="Single URL mode (indexes only the specified page URL)"
    )
    parser.add_argument(
        "-o", "--only-domain", 
        action="store_true", 
        help="Only index URLs belonging to the exact requested domain (excludes external links)"
    )
    parser.add_argument(
        "-is", "--ignore-sitemap", 
        action="store_true", 
        help="Ignore sitemap.xml during crawl discovery"
    )
    parser.add_argument(
        "-iso", 
        action="store_true", 
        help="Ignore sitemap.xml AND restrict crawl to same domain only"
    )
    parser.add_argument(
        "-f", "--html-php-only", 
        action="store_true", 
        help="Only index .html and .php files (ignores static assets/other file types)"
    )
    parser.add_argument(
        "-isof", 
        action="store_true", 
        help="Ignore sitemap.xml, restrict to same domain only, AND index only .html/.php pages"
    )
    parser.add_argument(
        "-dh", "--deindex-hostname", 
        action="store_true", 
        help="De-index all pages matching a requested domain/hostname from data.json"
    )
    parser.add_argument(
        "-ds", "-dp", "--deindex-single", "--dp", 
        action="store_true", 
        help="De-index a single specified page URL from data.json"
    )
    args = parser.parse_args()

    # --- Who Am I Mode ---
    if args.whoami:
        print("I am a search bot, designed by Jstoker")
        sys.exit(0)

    # Consolidate CLI default flags
    default_domain_only = args.only_domain or args.iso or args.isof
    default_ignore_sitemap = args.ignore_sitemap or args.iso or args.isof
    default_html_php_only = args.html_php_only or args.isof

    # --- Use Cue File Mode ---
    if args.usecue:
        if not os.path.exists(CUE_FILE):
            print(f"[ERROR] Cue file does not exist at {CUE_FILE}")
            sys.exit(1)

        with open(CUE_FILE, "r", encoding="utf-8") as f:
            cue_entries = [line.strip() for line in f if line.strip()]

        if not cue_entries:
            print(f"[INFO] {CUE_FILE} is empty. No domains/sub-URLs to crawl.")
            sys.exit(0)

        print(f"[CUE MODE] Found {len(cue_entries)} entry/entries in {CUE_FILE}.")
        
        for raw_entry in cue_entries:
            print(f"\n==========================================")
            print(f"Processing cue target: {raw_entry}")
            print(f"==========================================")
            process_target_entry(raw_entry, default_domain_only, default_ignore_sitemap, default_html_php_only)
            remove_domain_from_cue(raw_entry, CUE_FILE)

    # --- De-index Hostname Mode ---
    elif args.deindex_hostname:
        domain_input = input("Enter hostname/domain to de-index: ").strip()
        if not domain_input:
            print("[ERROR] No domain provided.")
            sys.exit(1)
        deindex_hostname(domain_input, OUTPUT_FILE)

    # --- De-index Single Page Mode (-ds or -dp) ---
    elif args.deindex_single:
        page_input = input("Enter single page URL to de-index: ").strip()
        if not page_input:
            print("[ERROR] No URL provided.")
            sys.exit(1)
        deindex_single_page(page_input, OUTPUT_FILE)

    # --- Single Page Index Mode (-s or -ip) ---
    elif args.single:
        single_url = input("Enter single URL to index: ").strip()
        if not single_url:
            print("[ERROR] No URL provided.")
            sys.exit(1)
        index_single_page_only(single_url, html_php_only=default_html_php_only)

    # --- Interactive Crawl Mode ---
    else:
        domain_input = input("Enter domain or sub-URL to index (with optional inline flags): ").strip()
        if not domain_input:
            print("[ERROR] No domain or URL provided.")
            sys.exit(1)

        process_target_entry(domain_input, default_domain_only, default_ignore_sitemap, default_html_php_only)

if __name__ == "__main__":
    main()