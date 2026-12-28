"""Layout contracts for editable fields and paragraph flow in high fidelity mode."""
from io import BytesIO
import unittest
from docx import Document
from docx.oxml.ns import qn
from paperword import body_flow,writer
from paperword.model import Box,Line,Page,Token


def label(text,x,y,w=25,size=10):
    box=Box(x,y,x+w,y+size)
    return Line(box,[Token(box,text,size,'Arial')])


def count(doc):
    return len(list(doc._element.iter(qn('w:txbxContent'))))


def reopened(doc):
    stream=BytesIO()
    doc.save(stream)
    stream.seek(0)
    return Document(stream)


def sample(lines,route='reading-spread'):
    return Page(1,1190 if route=='reading-spread' else 612,842,labels=lines,
                regions=[dict(type='physical-columns',route=route)])


class BodyFlow(unittest.TestCase):
    def test_edit_remains_in_column_and_folio_stays_independent(self):
        lines=[]
        for i in range(7):
            for x,t in [(45,'right after the first sentence'),(315,'another independent text column')]:
                lines.append(label(t,x,120+13*i,216))
        lines.append(label('17',55,795,12))
        page=sample(lines)
        doc=writer.build([page])
        self.assertEqual(count(doc),1)
        self.assertEqual(len(doc.tables),1)
        left,right=doc.tables[0].rows[0].cells
        self.assertEqual(len(left.paragraphs),1)
        self.assertEqual(left.text.count('first sentence'),7)
        self.assertGreater(doc.sections[0].bottom_margin.pt,46)
        left.paragraphs[0].add_run(' Additional material that must wrap inside the same column.')
        again=reopened(doc)
        self.assertIn('must wrap',again.tables[0].cell(0,0).text)
        self.assertEqual(again.tables[0].cell(0,1).text,right.text)
        self.assertFalse(again._element.xpath('.//w:trHeight[@w:hRule="exact"]'))
        self.assertEqual(count(writer.build([page])),1)
        self.assertEqual(len(page.labels),15)

    def test_keep_blank_cells_and_edit_values(self):
        labels=[]
        for i in range(9):
            y=80+13*i
            for j,x in enumerate([60,170,230,290,350]):
                if i==2 and j==2:continue
                labels.append(label(str(100+i*5+j),x,y,20))
        doc=writer.build([sample(labels,'aligned-statistics')])
        self.assertEqual(count(doc),0)
        self.assertEqual(len(doc.tables),1)
        cells=doc.tables[0].rows[2].cells
        self.assertEqual([c.text for c in cells],['110','111','','113','114'])
        cells[1].text='111123'
        restored=reopened(doc).tables[0]
        self.assertEqual(restored.cell(2,1).text,'111123')
        self.assertEqual(restored.cell(2,3).text,'113')

    def test_ambiguous_grid_never_guesses_a_cell(self):
        rows=[[label('date',10,i*12),label('3',80,i*12),label('4',120,i*12)]for i in range(4)]
        rows[1].append(label('5',122,12))
        self.assertIsNone(body_flow._grid(rows,200))

    def test_group_numeric_runs_only_inside_one_half(self):
        lines=[label(str(j),x,50+i*18,10)for i in range(8)
               for j,x in enumerate((30,100,200,625,700,800))]
        rest,tabs=body_flow._numeric_strips(lines,1190)
        self.assertEqual(len(rest),16)
        self.assertTrue(all(len(v)==3 for v in tabs.values()))
        self.assertEqual(sum(len(v)for v in tabs.values()),len(lines))
        doc=writer.build([sample(lines)])
        self.assertEqual(count(doc),16)
        self.assertEqual(len(doc._element.xpath('.//w:txbxContent//w:r/w:tab')),32)

    def test_keep_graph_labels_and_unrelated_layout(self):
        lines=[label('Positioned chart label',55,100+i*13,197)for i in range(8)]
        page=sample(lines,'bleed-title')
        self.assertEqual(count(writer.build([page])),8)
        page=sample(lines)
        page.regions.append(dict(type='editable-cluster'))
        d=Document()
        self.assertFalse(body_flow.write(d,d.add_paragraph(),page))
        self.assertFalse(d.tables)

    def test_body_column_does_not_continue_through_obstruction(self):
        lines=[label('A paragraph that should not move',50,100+i*13,210)for i in range(10)]
        lines.append(label('Figure',110,270,40))
        lines.append(label('9',90,270,10))
        self.assertFalse(body_flow._lanes(sample(lines)))
