"""Genera el informe PDF a partir de informe_fuente.txt."""
from html import escape
from pathlib import Path

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Spacer


directorio = Path(__file__).parent
azul = colors.HexColor('#102031')
verde = colors.HexColor('#127B67')
normal = ParagraphStyle('Cuerpo', fontName='Helvetica', fontSize=11, leading=16, textColor=azul, spaceAfter=10)
titulo = ParagraphStyle('Titulo', parent=normal, fontName='Helvetica-Bold', fontSize=18, leading=23,
                        textColor=verde, spaceBefore=11, spaceAfter=8)
portada = ParagraphStyle('Portada', parent=titulo, fontSize=46, leading=52, textColor=azul)


def pie(canvas, doc):
    canvas.setStrokeColor(verde)
    canvas.line(52, 52, A4[0] - 52, 52)
    canvas.setFillColor(azul)
    canvas.setFont('Helvetica', 9)
    canvas.drawString(52, 36, 'VOLTIFY   /   EVALUACIÓN 4')
    canvas.drawRightString(A4[0] - 52, 36, str(doc.page))


def generar():
    elementos = []
    texto = (directorio / 'informe_fuente.txt').read_text(encoding='utf-8')
    secciones = texto.lstrip('# ').split('\n# ')
    for seccion in secciones:
        cabecera, *lineas = seccion.splitlines()
        numero = int(cabecera.partition('.')[0])
        if numero in (2, 6, 10, 14):
            elementos.append(PageBreak())
        if numero == 1:
            elementos.append(Spacer(1, 126))
        else:
            elementos.append(Paragraph(escape(cabecera), titulo))
        for linea in lineas:
            if linea:
                formato = portada if numero == 1 and linea == 'Voltify' else normal
                elementos.append(Paragraph(escape(linea), formato))
    documento = SimpleDocTemplate(
        str(directorio / 'Voltify_ES4_Informe.pdf'), pagesize=A4, rightMargin=52, leftMargin=52,
        topMargin=46, bottomMargin=72, title='Voltify | Evaluación 4',
        author='Raúl Felipe Infante Guzmán',
    )
    documento.build(elementos, onFirstPage=pie, onLaterPages=pie)


if __name__ == '__main__':
    generar()
