"""Find conservative implementation associations for arXiv papers in the local archive.

A match describes provenance only. The code audit separately checks the repository's
availability and contents. No network access, URL resolution or project execution.
"""
from collections import defaultdict
import html
import re
import unicodedata
from urllib.parse import urlsplit


ARXIV = r'[0-9]{2}(?:0[1-9]|1[0-2])\.[0-9]{4,5}'
SLUG = r'[A-Za-z0-9][A-Za-z0-9-]{0,38}/[A-Za-z0-9_.-]{1,100}'
ARTICLE = re.compile(r'arxiv:(' + ARXIV + r')(?:v[1-9][0-9]*)?$', re.I)
SELF_CITATION = re.compile(r'(?<![\w./])arxiv(?:\s*:|\s+)\s*(' + ARXIV + r')(?:v[1-9][0-9]*)?(?!\w|\.\d)', re.I)
URL = re.compile(r'https?://[^\s<>{}\[\]()"\']+', re.I)
PRINTED_URL = re.compile(
    r'(?<![\w./-])https?:\s*//(?:www\.)?github\.com/([\w-]{1,39})/\s*([a-zA-Z0-9_.-]{1,100})(?![\w.-])',re.I)
PRINTED_SLUG = re.compile(
    r'\b(?:our )?github (?:code |project )?(?:repository|repo)\s*'
    r'(?:(?:can be accessed|is available|is hosted) (?:here|at)\s*)?[:：]\s*('+SLUG+r')(?![\w.-])', re.I)
DISCLOSURE = re.compile(r'\b(?:our (?:code|implementation|repository|project)|source code|'
                        r'(?:codes?|implementation|repository|scripts?|software)\b.{0,72}\b'
                        r'(?:available|accessed|public|released|provided|accessible|hosted|found)|'
                        r'(?:we (?:release|provide|share)|open[- ]source) (?:the |our )?(?:code|implementation))\b',re.I)
UNRELATED = re.compile(
    r'\b(?:unofficial|unofficially|re[- ]?implement(?:ation|ed|s|ing)?|third[- ]party|non[- ]official|'
    r'not (?:the )?official|not affiliated|independent implementation|my implementation|student project|'
    r'reproduction (?:of|for)|replication (?:of|for)|attempt to reproduce|reproducing|reproduced from|'
    r'fork(?:ed)?(?: of| from)?|mirror(?:ed)?|inspired by|adaptation of|awesome|'
    r'curated (?:list|collection)|reading list|paper (?:list|collection)|bibliography|'
    r'coursework|survey of|solutions? to|implementation by others|third party|replicating|paper summary|literature notes)\b',re.I)
NON_SOURCE = re.compile(r'\b(?:unavailable|not (?:yet )?(?:published|available|accessible|released)|'
                        r'baseline|competitor|third[- ]party|instead of|prior work|other methods|'
                        r'compared (?:to|with)|comparison (?:to|with)|benchmark against)\b', re.I)
CLAIM = re.compile(r'\b(?:official (?:[\w-]+ ){0,2}(?:implementation|repository|repo|code|codebase)|'
                   r'(?:code|implementation|repository) (?:for|of) our (?:work|study|paper))\b', re.I)
PROJECT = re.compile(r'\b(?:implementation|code|repository|software|toolkit|repo|codebase)\b', re.I)
PAGE = re.compile(r'https?://([a-zA-Z0-9-]{1,39})\.github\.io(?:/|(?=\s|$))', re.I)


def normalized(text):
    text = html.unescape(text or '').casefold()
    if not text.isascii():
        text = ''.join(c for c in unicodedata.normalize('NFKD', text) if not unicodedata.combining(c))
    return ' '.join(re.findall('[a-z0-9]+', text))


def slug(value):
    value = value.lower().rstrip('.')
    if value.endswith('.git'):
        value = value[:-4]
    if (re.fullmatch(SLUG,value) and value.split('/')[0] not in
            ('orgs','users','features','search','issues','pulls','topics','marketplace','sponsors')
            and '..' not in value and not value.endswith('/.')):
        return value
    return ''


def paper_url_id(value):
    if not isinstance(value,str):
        return ''
    try:
        url = urlsplit(value.rstrip('.,;'))
    except ValueError:
        return ''
    if url.scheme not in ('http','https'):
        return ''
    host = url.netloc.lower()
    if host in ('arxiv.org','www.arxiv.org','export.arxiv.org'):
        m = re.fullmatch(r'/(?:abs|pdf|html)/('+ARXIV+r')(?:v[1-9][0-9]*)?(?:\.pdf)?/?',url.path,re.I)
    elif host in ('doi.org','dx.doi.org'):
        m = re.fullmatch(r'/10\.48550/arxiv\.('+ARXIV+r')(?:v[1-9][0-9]*)?/?',url.path,re.I)
    else:
        return ''
    return m[1] if m else ''


def article_links(text):
    """Recover an explicitly printed source location, including split PDF line spacing."""
    for match in PRINTED_URL.finditer(text):
        lead = text[max(0,match.start()-138):match.start()]
        if (DISCLOSURE.search(lead) and not UNRELATED.search(lead) and not NON_SOURCE.search(lead)
                and (repo:=slug(match[1]+'/'+match[2]))):
            yield repo
    for match in PRINTED_SLUG.finditer(text):
        lead = text[max(0,match.start()-72):match.start()]
        if not UNRELATED.search(lead) and not NON_SOURCE.search(lead) and (repo:=slug(match[1])):
            yield repo


def consistent_owner(owner, authors):
    """Only an additional corroborating signal. Never infer identity from a surname."""
    login = re.sub('[^a-z]','',owner.lower())
    for item in authors:
        name = item[0] if isinstance(item,(list,tuple)) and item else item
        if not isinstance(name,str):
            continue
        parts = normalized(name).split()
        if len(parts)<2 or len(parts[0])<2 or len(parts[-1])<2:
            continue
        combos = {''.join(parts),parts[0]+parts[-1],parts[-1]+parts[0]}
        if any(len(k)>=7 and login in {k,k+'group',k+'lab'} for k in combos):
            return True
    return False


def project_ids(row, text):
    result = {m[1] for m in SELF_CITATION.finditer(text)}
    for u in [*(row.get('relatedUrls') or []), *URL.findall(text)]:
        if (value:=paper_url_id(u)):
            result.add(value)
    return result


def match_links(papers, projects):
    """Return one corroborated slug per unambiguous paper. Inputs are archive records."""
    titles = defaultdict(list)
    papers_by_id, page_owners, direct, candidates = {}, {}, {}, defaultdict(dict)
    for row in papers:
        key = row.get('id') or ''
        identity = ARTICLE.fullmatch(key)
        if not identity or row.get('pmcid'):
            continue
        if row.get('arxivId') and not re.fullmatch(re.escape(identity[1])+r'(?:v[1-9][0-9]*)?',row['arxivId']):
            continue
        abstract = ' '.join(dict.fromkeys(s for s in (row.get('abstract'),row.get('originalAbstract')) if s))
        sources = set(article_links(' '.join(abstract.split())))
        if sources:
            if len(sources)==1:
                direct[key] = (next(iter(sources)), 'The abstract explicitly identifies this GitHub repository for the study code.')
            # A primary citation takes precedence even when it is ambiguous.
            continue
        title = normalized(row.get('title'))
        tokens = title.split()
        if len(tokens)<5 or len(title)<32:
            continue
        titles[tuple(tokens[:5])].append((key,title))
        page_owners[key] = {s.lower() for s in PAGE.findall(abstract)}
        papers_by_id[key] = (identity[1],row.get('authors') or [])
    for r in projects:
        if r.get('kind')!='github' or r.get('fork') or r.get('isFork'):
            continue
        name = slug(r.get('fullName') or '')
        if not name or ('github:'+name)!=(r.get('id') or '').lower():
            continue
        if (r.get('url') or '').rstrip('/').lower()!='https://github.com/'+name:
            continue
        summary, readme = r.get('summary') or '', r.get('readmeExcerpt') or ''
        text = summary+' '+readme
        if len(text)<32 or UNRELATED.search(text) or UNRELATED.search(name.replace('-',' ').replace('_',' ')):
            continue
        # Do not create a title by joining two unrelated fields or by stripping URLs.
        title_hits = set()
        for section in [summary,readme]:
            if len(section)<30:
                continue
            section_norm = normalized(section)
            tokens = section_norm.split()
            for i in range(len(tokens)-4):
                for key,title in titles.get(tuple(tokens[i:i+5]),()):
                    before, sep, _ = (' '+section_norm+' ').partition(' '+title+' ')
                    if not sep or len(before) > 140 or re.search(r'\b(?:references?|related work|cites?|citation|baseline|compared with)\b', before):
                        continue
                    if len(before.strip()) <= 12 or PROJECT.search(before):
                        title_hits.add(key)
        if len(title_hits)!=1:
            continue
        key = next(iter(title_hits))
        owner = name.split('/')[0]
        article_id,authors = papers_by_id[key]
        refs = project_ids(r,text)
        if refs and refs!={article_id}:
            continue
        if article_id in refs:
            reason = 'The catalog entry matches the full paper title and links its arXiv identifier. Repository authorship is unverified.'
        elif owner in page_owners[key] and PROJECT.search(text):
            reason = 'The abstract links a project page under this account and the repository description matches the full paper title.'
        elif CLAIM.search(text) and consistent_owner(owner,authors):
            reason = 'The repository claims to accompany the paper, matches its full title and has an account name consistent with a listed author.'
        else:
            continue
        candidates[key][name] = reason
    for key,by_repo in candidates.items():
        if len(by_repo)==1:
            direct[key] = next(iter(by_repo.items()))
    return {key:dict(repository=name,evidence=why,url='https://github.com/'+name)
            for key,(name,why) in sorted(direct.items())}
