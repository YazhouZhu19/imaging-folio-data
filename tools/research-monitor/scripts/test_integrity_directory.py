import unittest
from datetime import datetime, timezone
if __package__:
    from .integrity_directory import validate_row, validate_access
else:
    from integrity_directory import validate_row, validate_access


class FrozenCohort(unittest.TestCase):
    def test_access_receipts_must_match_both_lookups(self):
        stamp = datetime.now(timezone.utc).isoformat()
        name = 'test/repo'
        sig = '3'*16
        target = {name:(sig,stamp)}
        receipt = dict(name=name,sig=sig,stamp=stamp,status='unavailable',graphQL='NOT_FOUND',http=404)
        validate_access({name:receipt},target)
        for changed in [dict(sig='old'),dict(http=403),dict(graphQL='RATE_LIMITED'),dict(status='empty')]:
            with self.assertRaises(ValueError):
                validate_access({name:{**receipt,**changed}},target)
        with self.assertRaises(ValueError):
            validate_access({},target)

    def test_commit_and_tree_required(self):
        sig='1'*16
        row=['test/repo',datetime.now(timezone.utc).isoformat(),'source','a'*40,'b'*40,2,1,None,sig]
        validate_row(row,sig)
        for i,x in [(0,'../../outside'),(1,'1999-01-01T00:00:00Z'),(2,'unavailable'),(2,'indeterminate'),
                    (3,None),(4,None),(5,0),(6,-1),(7,'/redirect'),(8,'0'*16)]:
            changed=row.copy()
            changed[i]=x
            with self.assertRaises(ValueError):
                validate_row(changed,sig)

    def test_sha256_repositories_keep_both_complete_ids(self):
        sig='3'*16
        row=['test/modern', datetime.now(timezone.utc).isoformat(), 'source', 'a'*64, 'b'*64, 7, 3, None, sig]
        validate_row(row,sig)
        row[4]='b'*40
        with self.assertRaises(ValueError):
            validate_row(row,sig)

    def test_inaccessible_is_distinct_from_empty(self):
        sig='2'*16
        row=['test/project',datetime.now(timezone.utc).isoformat(),'unavailable',None,None,0,0,None,sig]
        validate_row(row,sig)
        row[2]='empty'
        with self.assertRaises(ValueError):
            validate_row(row,sig)
