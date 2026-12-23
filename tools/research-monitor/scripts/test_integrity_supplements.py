"""Regression checks on synthetic fixtures with no participant data."""
from hashlib import md5
from io import BytesIO
import unittest
import zipfile

if __package__:
    from .integrity_fulltext import digest_for, verify
    from .integrity_supplements import sources, examine
else:
    from integrity_fulltext import digest_for, verify
    from integrity_supplements import sources, examine


class SupplementTests(unittest.TestCase):
    def test_catalog_identity_and_body(self):
        row = dict(pmcid='PMC3', doi='10.1/abc', pmid='42')
        raw = b'<article><front><article-meta><article-id pub-id-type="pmid">42</article-id></article-meta></front><body/></article>'
        digest = md5(raw).hexdigest()
        base = 's3://pmc-oa-opendata/PMC3.1/'
        meta = dict(row, version=1, is_pmc_openaccess=True, is_retracted=False,
                    xml_url=base+'PMC3.1.xml?md5='+digest, media_urls=[
                        base+'data.xlsx?md5='+digest, base+'../other.csv?md5='+digest])
        self.assertEqual(digest_for(row, meta), digest)
        self.assertEqual(sources(row, meta)[digest][0], 'data.xlsx')
        for change in (dict(is_retracted=True), dict(pmcid='PMC2'), dict(doi='10.1/xyz')):
            self.assertFalse(sources(row, dict(meta, **change)))
        self.assertTrue(verify(row, raw, digest))
        self.assertFalse(verify(dict(row, pmid='55'), raw, digest))
        self.assertFalse(verify(row, raw+b' ', digest))
        missing = raw.replace(b'<body/>', b'')
        self.assertFalse(verify(row, missing, md5(missing).hexdigest()))

    def test_distinct_observers_and_ties(self):
        def result(label, mod):
            body = 'reader_1,'+label+'\n'+''.join(f'{i%mod},{i%mod}\n' for i in range(52))
            return examine('x.csv', body.encode()).get('matchingReaders', 0)
        self.assertEqual(result('reader_2', 52), 1)
        self.assertEqual(result('reader_1', 52), 0)
        self.assertEqual(result('reader_2', 3), 0)

    def test_sequences(self):
        block = ''.join(','.join(str(i+j/10000) for j in range(1, 5))+'\n' for i in range(8)).encode()
        self.assertNotIn('repeatedBlocks', examine('x.csv', block))
        self.assertEqual(examine('x.csv', block*2)['repeatedBlocks'], 1)
        self.assertNotIn('repeatedBlocks', examine('x.csv', b'1,2,3,4\n'*100))

    def test_scan_formula_without_evaluation(self):
        stream = BytesIO()
        with zipfile.ZipFile(stream, 'w') as z:
            z.writestr('xl/worksheets/sheet1.xml', '<worksheet><row><c r="A1"><f>RANDBETWEEN(1,2)</f></c></row></worksheet>')
        self.assertEqual(examine('test.xlsx', stream.getvalue())['randomFormulas'], 1)
