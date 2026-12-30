"""Stream prompt searches from the public catalogs independently of local media."""
import json
import re
import sqlite3
from collections import deque

from sources import ARCHIVE_FILTERS, COMMONS, commons_rows, archive_detail, commons_detail, commons_query, get, loc_detail, nasa_detail, text
from vision import ALTERNATIVES, GAME, catalog_queries, prompt_parts, subject_words


def phrases(prompt, terms):
    # Treat explicit terms as additional routes, never as a replacement for the brief.
    suggested = catalog_queries(prompt, "")
    extra = catalog_queries(prompt, terms) if terms.strip() else []
    # Keep coherent subjects and alternate names. Avoid stray fragments like
    # "off visible" or "hour highway" from slicing a long visual brief.
    positive,clauses,_ = prompt_parts(prompt,"")
    clean = re.sub(r"\b(?:golden hour|blue hour|black and white|low light|slow motion|hazy|"
                   r"close.up|wide shot|moody|grainy|dreamy|faded|vintage|\d{4}s?)\b", " ",positive,flags=re.I)
    generic = {"people","person","man","woman","hands","kids","children","day","night","busy",
               "visible","off","outdoor","indoor","showing","background","foreground"}
    nouns = [w for w in subject_words(clean) if w not in generic]
    routes = extra + suggested[:1]
    routes += [value for pattern,value in ALTERNATIVES if re.search(pattern,positive,re.I)]
    if nouns:
        routes.append(" ".join(nouns[:2]))
        if len(nouns)>2:
            routes.append(" ".join(nouns[-2:]))
    for clause in clauses:
        words = subject_words(clause)
        if words and any(word in nouns for word in words):
            routes.append(" ".join(words[:4]))
    return list(dict.fromkeys(q for q in routes if re.search(r"\w",q)))


def fetch(source, phrase, cursor):
    """Return the provider's lightweight matches and next cursor, before file lookup."""
    words = re.findall(r"[\w'-]+", phrase)
    if source in ARCHIVE_FILTERS:
        terms = ' AND '.join(f'"{w}"' for w in words)
        scope = ARCHIVE_FILTERS[source].replace('NOT collection:', '-collection:')
        page, after = cursor or (1, "")
        query = f'{scope} AND ({terms})'
        if after:
            query += f' AND identifier:["{after}" TO *]'
        result = get('https://archive.org/advancedsearch.php',
            [('q',query),('rows',100),('page',page),('output','json'),
             ('sort[]','identifier asc')]+[('fl[]',field) for field in
             ('identifier','title','subject','date','description','collection')])['response']
        rows = result['docs']
        more = page*100 < int(result['numFound'])
        if more and not rows:
            raise ValueError('Archive stopped before its reported total')
        if not more:
            return rows,None
        # Restart in an overlapping identifier range before the provider's offset ceiling.
        # Pool deduplicates the inclusive boundary.
        if page >= 90:
            last = rows[-1]['identifier']
            if not re.fullmatch(r"[\w.-]+",last) or last==after:
                raise ValueError("Archive identifier pagination stalled")
            return rows, (1,last)
        return rows,(page+1,after)
    if source == 'nasa':
        page = cursor or 1
        data = get('https://images-api.nasa.gov/search', dict(q=phrase,media_type='video',
                                                              page=page,page_size=100))['collection']
        rows = data['items']
        total = data.get('metadata',{}).get('total_hits')
        more = page*100 < int(total) if total is not None else bool(rows)
        if not rows and more:
            raise ValueError("NASA stopped before its reported total")
        return rows, page+1 if more else None
    if source == 'loc':
        page = cursor or 1
        data = get('https://www.loc.gov/film-and-videos/', dict(fo='json',q=phrase,c=100,sp=page))
        rows = data['results']
        last = data.get('pagination',{}).get('total')
        more = page < int(last) if last else bool(rows)
        if more and not rows:
            raise ValueError("LOC stopped before its last page")
        return rows, page+1 if more else None
    if source != 'commons':
        raise ValueError('Unknown source')
    params = dict(action='query',format='json',formatversion=2,list='search',srnamespace=6,
                  srsearch=' '.join(words)+' filetype:video',srlimit=50,srprop='snippet')
    offset = (cursor or {}).get('sroffset',0)
    try:
        params.update(cursor or {})
        data = get(COMMONS,params)
        if data.get('error'):
            raise ValueError(data['error'].get('info','Commons search unavailable'))
        return data['query']['search'], data.get('continue')
    except (OSError,ValueError):
        if offset % 50 or offset >= 100:
            raise ValueError("Commons search unavailable past the fallback window")
        rows = commons_rows(phrase,1+offset//50,50)
        return rows, {'sroffset':offset+50} if len(rows)==50 else None


def describe(source, row):
    if source == 'nasa':
        row = row['data'][0]
    identity = row.get(dict(nasa='nasa_id',commons='pageid',loc='id').get(source,'identifier'))
    title = text(row.get('title'))
    desc = ' '.join(text(row.get(k))[:1200] for k in ('subject','description','keywords','snippet','date','date_created'))
    return identity, title, desc


def resolve(source,row):
    if source in ARCHIVE_FILTERS:
        return archive_detail(row,source)
    if source=='commons':
        if row.get('imageinfo'):
            return commons_detail(row)
        return [clip for item in commons_query([('pageids',row['pageid'])]) for clip in commons_detail(item)]
    return (loc_detail if source=='loc' else nasa_detail)(row)


def pages(source, anchors, cancelled):
    """Round-robin query variants, stopping only at exhaustion, cancellation or an explicit failure."""
    pending = deque((phrase,None,set()) for phrase in anchors)
    retried = set()
    while pending and not cancelled():
        phrase,cursor,seen = pending.popleft()
        try:
            rows,following = fetch(source,phrase,cursor)
            if cancelled():
                return
            if source in ARCHIVE_FILTERS:
                for row in rows:
                    groups = row.get("collection") or []
                    if groups and ("prelinger" in groups) != (source=="prelinger"):
                        raise ValueError("Archive returned records from the wrong collection")
            signature = tuple(describe(source,row)[0] for row in rows)
            if signature in seen or (following is not None and following==cursor):
                raise ValueError("Provider repeated a result page")
            if following is not None:
                seen.add(signature)
                pending.append((phrase,following,seen))
            yield phrase,rows,''
        except (OSError,ValueError,KeyError,IndexError,TypeError) as exc:
            token = (phrase, str(cursor))
            if isinstance(exc,OSError) and getattr(exc,'code',None) in (None,500,502,503,504) and token not in retried:
                retried.add(token)
                pending.append((phrase,cursor,seen))
            else:
                yield phrase,[],f'{phrase}: {exc}'


class Pool:
    """An on-disk temporary shortlist per search, discarded when its job expires."""
    def __init__(self, query, anchors):
        self.db = sqlite3.connect('',check_same_thread=False)
        self.words = set(subject_words(prompt_parts(query,'')[0]))
        self.anchors = [q.casefold() for q in anchors]
        self.games = bool(GAME.search(query))
        self.db.executescript('''
            CREATE TABLE hits (source TEXT, id TEXT, priority REAL, payload TEXT, used INTEGER DEFAULT 0,
                               PRIMARY KEY(source,id));
            CREATE INDEX ranked ON hits(source,used,priority DESC);
        ''')

    def add(self, source, phrase, rows):
        values = []
        for pos,row in enumerate(rows):
            identity,title,desc = describe(source,row)
            if not identity or (not self.games and GAME.search(title)):
                continue
            label = title.casefold()
            body = desc.casefold()
            overlap = len(self.words.intersection(subject_words(label)))
            clues = len(self.words.intersection(subject_words(body)))
            exact = max((len(q.split()) for q in self.anchors if q in label),default=0)
            # Strong subject phrases outrank isolated adjectives and generic single-word queries.
            priority = 5*exact + 4*overlap + 2*clues + len(phrase.split()) + 1/(1+pos)
            values.append((source,str(identity),priority,json.dumps(row)))
        before = self.db.total_changes
        with self.db:
            self.db.executemany('INSERT OR IGNORE INTO hits(source,id,priority,payload) VALUES(?,?,?,?)',values)
            added = self.db.total_changes-before
            self.db.executemany('UPDATE hits SET priority=? WHERE source=? AND id=? AND priority<?',
                                [(v,s,k,v) for s,k,v,_ in values])
        return added

    def take(self, source):
        row = self.db.execute('SELECT id,payload FROM hits WHERE source=? AND used=0 ORDER BY priority DESC LIMIT 1',
                              (source,)).fetchone()
        if row:
            with self.db:
                self.db.execute('UPDATE hits SET used=1 WHERE source=? AND id=?',(source,row[0]))
            return json.loads(row[1])

    def remaining(self):
        return self.db.execute('SELECT count(*) FROM hits WHERE used=0').fetchone()[0]
