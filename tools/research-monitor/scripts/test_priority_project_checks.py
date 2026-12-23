import json
import unittest

if __package__:
    from .priority_project_checks import measurements, MANIFEST
else:
    from priority_project_checks import measurements, MANIFEST


class ProjectEvidence(unittest.TestCase):
    def test_artifact_inventory(self):
        proof = json.loads(MANIFEST.read_bytes())
        files = {row['path'] for row in proof['matches']}
        self.assertEqual(len(files), 10)
        self.assertEqual([sum(p.endswith(ext) for p in files) for ext in ['.png','.ipynb','.csv']], [6,3,1])
        self.assertEqual(len(proof['versions']), 2)

    def test_saved_epoch_is_distinct_from_configuration(self):
        cell = dict(cell_type='code', source=['MAX_EPOCHS = 50\n', '{"max_epochs":20,"best_validation_dice":0.6771}'])
        run = lambda: measurements(json.dumps(dict(cells=[cell])))
        self.assertEqual(run()['literalDescription']['dice'], 0.6771)
        self.assertIsNone(run()['best'])
        line = 'Epoch [1/50] Loss: 0.3 | Dice: 0.4550 | IoU: 0.3510'
        cell['outputs'] = [dict(output_type='stream', text=[line])]
        self.assertEqual(run()['best'], dict(epoch=1,dice=0.455,iou=0.351))
        cell['outputs'][0]['text'] = [line,line]
        with self.assertRaises(ValueError):
            run()
