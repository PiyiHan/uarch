import json
from pathlib import Path
import tempfile
import unittest
from uarch import collect_submission


class HandoffTests(unittest.TestCase):
    def test_artifacts(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp).resolve()/'work'
            work.mkdir()
            (work/'file').write_text('test')
            (work.parent/'other').write_text('outside')
            (work/'link').symlink_to(work.parent/'other')
            def submit(path):
                (work/'submission.json').write_text(json.dumps({
                    'summary':'done', 'assumptions':'demo', 'artifacts':[path]}))
                return collect_submission(work)
            self.assertEqual(len(submit('file')['artifacts']['file']), 64)
            data = json.loads((work/'submission.json').read_text())
            data['artifacts'].append('submission.json')
            (work/'submission.json').write_text(json.dumps(data))
            self.assertEqual(list(collect_submission(work)['artifacts']), ['file'])
            for path in ('../other','link','missing','submission.json'):
                with self.assertRaises((ValueError, OSError)):
                    submit(path)

    def test_inference_points(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp).resolve()
            (work/'model.py').write_text('# demo')
            point = dict(id='reset',claim='data=0',evidence='initial reset',probe='reset midstream')
            data = dict(summary='model',assumptions='synchronous',artifacts=['model.py'],inferences=[point])
            path = work/'submission.json'
            path.write_text(json.dumps(data))
            self.assertEqual(collect_submission(work)['inferences'],[point])
            data['inferences'].append(point)
            path.write_text(json.dumps(data))
            with self.assertRaises(ValueError):
                collect_submission(work)
