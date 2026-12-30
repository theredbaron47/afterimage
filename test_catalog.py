import time
import unittest
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

import catalog
from app import Search
from sources import SOURCES


class CatalogTest(unittest.TestCase):
    def test_depth_and_resume(self):
        # The only title match appears on the last page, well beyond the old limit.
        pages, decoded = [], []
        def fetch(source, phrase, cursor):
            n = cursor or 1
            pages.append(n)
            return [dict(identifier=str(n),title='highway' if n==9 else 'road')], n+1 if n<9 else None

        def resolve(source,row):
            return [dict(id=source+':'+row['identifier'],title=row['title'])]

        def analyze(key,reel,*args):
            decoded.append(reel['id'])

        with TemporaryDirectory() as folder, patch('app.Ranker'), patch('catalog.fetch',fetch), patch('catalog.resolve',resolve):
            s = Search(folder)
            s.encoder = Mock()
            s.analyze = analyze
            key = s.start('highway','','',['archive'],False,False,1)
            self.wait(s,key)
            self.assertEqual(pages,list(range(1,10)))
            self.assertIn('archive:9',decoded)
            self.assertEqual(s.status(key)['sources']['archive']['count'],9)
            self.assertEqual(s.status(key)['remaining'], 0)
            while s.status(key)['next_page']:
                s.more(key)
                self.wait(s,key)
            self.assertEqual(len(set(decoded)),9)
            self.assertEqual(len(decoded),9)
            self.assertEqual(len(pages),9)

    def wait(self, search, key):
        for _ in range(300):
            if search.status(key).get('settled'):
                break
            time.sleep(.01)
        self.assertEqual(search.status(key)['state'],'done',search.status(key)['issues'])

    def test_all_sources_even_with_empty_index(self):
        seen = set()
        def fetch(source, phrase, cursor):
            seen.add(source)
            if source=='loc':
                raise ValueError("provider busy")
            return [],None
        with TemporaryDirectory() as folder,patch('catalog.fetch',fetch),patch('app.Ranker'):
            s = Search(folder)
            s.encoder = Mock()
            key = s.start('rocket','','',list(SOURCES),False,False,1)
            self.wait(s,key)
            self.assertEqual(seen,set(SOURCES))
            self.assertEqual(s.status(key)['sources']['loc']['state'],'error')
            seen.clear()
            key = s.start('rocket','','',list(SOURCES),False,True,1)
            self.wait(s,key)
            self.assertFalse(seen)

    def test_repeated_page_and_query_expansion(self):
        with patch('catalog.fetch',side_effect=[([dict(identifier='a')],1),([dict(identifier='a')],2),
                                                ([dict(identifier='a')],3),([],None)]):
            rows=list(catalog.pages('archive',['train','rail'],lambda:False))
        self.assertIn('repeated',rows[2][2])
        self.assertEqual(len(rows),4)
        self.assertIn('highway',catalog.phrases('hazy 1970s golden hour highway','roads'))
        self.assertIn('ice skating',catalog.phrases('people ice skating outdoors',''))

    def test_cross_query_duplicate(self):
        pool=catalog.Pool('train',['train'])
        self.addCleanup(pool.db.close)
        row=dict(identifier='123',title='train')
        self.assertEqual(pool.add('archive','rail',[row,row]),1)
        self.assertEqual(pool.take('archive'),row)
        self.assertEqual(pool.add('archive','train',[row]),0)
        self.assertIsNone(pool.take('archive'))
