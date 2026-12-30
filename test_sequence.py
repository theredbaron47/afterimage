"""Inexpensive regressions independent of the checkpoints."""
import unittest
from sequence import context_ok, page


class ReviewTests(unittest.TestCase):
    def test_context(self):
        clip = dict(title='Central Park', description='Outdoor skating in New York', date='1902')
        self.assertTrue(context_ok('skating in new york in 1902',clip))
        self.assertFalse(context_ok('skating in Paris',clip))
        self.assertFalse(context_ok('skating in 1920s',clip))
        self.assertFalse(context_ok('world war ii',clip))

    def test_duplicate_upload_and_same_reel(self):
        def reel(name,score,times):
            return dict(id=name,title=name,score=score,moments=[
                dict(lane='direct',seek=t,fingerprint='abcd',score=score) for t in times])
        rows = [reel('copy',65,[2]),reel('original',90,[2,6])]
        self.assertEqual([(r['id'],m['seek']) for r,m in page(rows)],
                         [('original',2),('original',6)])

    def test_supporting_excluded(self):
        row = dict(id='a',title='test',score=85,moments=[dict(lane='supporting')])
        self.assertEqual(page([row]),[])


if __name__=='__main__':
    unittest.main()
