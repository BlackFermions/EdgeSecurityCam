import unittest
from tools.evaluar_rostro import evaluate


class EvaluationTests(unittest.TestCase):
    def test_labels_do_not_treat_missing_faces_as_unknown_or_blank_as_truth(self):
        rows=[{'real':''},{'real':'Diego','resultado':'sin_cara'},
              {'real':'Diego','mejor':'Diego','similitud':'0.67'},
              {'real':'DESCONOCIDO','mejor':'Diego','similitud':'0.61'},
              {'real':'Diego','mejor':'Brayan','similitud':'0.5'},
              {'real':'Diego','mejor':'Diego','similitud':'0.4'},
              {'real':'DESCONOCIDO','mejor':'Diego','similitud':'0.2'}]
        result=evaluate(rows)
        self.assertEqual(result['comparados_etiquetados'],5)
        self.assertEqual(result['sin_comparacion'],1)
        self.assertEqual(result['sin_etiquetar'],1)
        self.assertEqual(result['nombre_correcto'],1)
        self.assertEqual(result['nombre_incorrecto'],2)
        self.assertEqual(result['via_confirmacion_unica_incorrecta'],1)
        self.assertEqual(result['sin_nombre_conocido'],1)
        self.assertEqual(result['sin_nombre_desconocido'],1)

    def test_runner_up_margin_prevents_ambiguous_name(self):
        result=evaluate([{'real':'Diego','mejor':'Diego','similitud':'0.7',
                          'segundo':'Brayan','similitud_segundo':'0.65'}])
        self.assertEqual(result['sin_nombre_conocido'],1)
        self.assertNotIn('nombre_correcto',result)


if __name__=='__main__': unittest.main()
