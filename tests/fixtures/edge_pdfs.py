"""Writes edge.pdf and rot.pdf: hand-made pages for paths the corpus does not reach (see compare-edge.sh)."""
import sys
def pdf(pages, extra_objs=None, path='x.pdf', rotate=None, trim=None):
    objs=[]
    def add(s): objs.append(s); return len(objs)
    catalog=add(None); pages_id=add(None)
    font=add(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>")
    sep=add(b"[/Separation /Black /DeviceCMYK << /FunctionType 2 /Domain [0 1] /C0 [0 0 0 0] /C1 [0 0 0 1] /N 1 >>]")
    spot=add(b"[/Separation /Pantone#20123 /DeviceCMYK << /FunctionType 2 /Domain [0 1] /C0 [0 0 0 0] /C1 [0 1 0 0] /N 1 >>]")
    idx=add(b"[/Indexed /DeviceGray 1 <00FF>]")
    idxrgb=add(b"[/Indexed /DeviceRGB 1 <000000FF0000>]")
    pat_content=b"1 0 0 rg 0 0 5 5 re f"
    pat=add(b"<< /PatternType 1 /PaintType 1 /TilingType 1 /BBox [0 0 10 10] /XStep 10 /YStep 10 /Resources << >> /Length %d >>\nstream\n%s\nendstream" % (len(pat_content), pat_content))
    mask_content=b"0 1 0 rg 0 0 600 600 re f"
    smask_form=add(b"<< /Type /XObject /Subtype /Form /BBox [0 0 600 600] /Group << /S /Transparency /CS /DeviceRGB >> /Length %d >>\nstream\n%s\nendstream" % (len(mask_content), mask_content))
    gs=add(b"<< /Type /ExtGState /SMask << /S /Luminosity /G %d 0 R >> >>" % smask_form)
    res=b"<< /Font << /F1 %d 0 R >> /ColorSpace << /SepK %d 0 R /Spot %d 0 R /Ix %d 0 R /IxR %d 0 R >> /Pattern << /P1 %d 0 R >> /ExtGState << /G1 %d 0 R >> >>" % (font, sep, spot, idx, idxrgb, pat, gs)
    kids=[]
    for content in pages:
        c=add(b"<< /Length %d >>\nstream\n%s\nendstream" % (len(content), content))
        box=b""
        if rotate: box+=b" /Rotate %d" % rotate
        if trim: box+=b" /TrimBox [%s] /CropBox [%s]" % (trim, trim)
        kids.append(add(b"<< /Type /Page /Parent %d 0 R /MediaBox [0 0 600 600]%s /Resources %s /Contents %d 0 R >>" % (pages_id, box, res, c)))
    objs[catalog-1]=b"<< /Type /Catalog /Pages %d 0 R >>" % pages_id
    objs[pages_id-1]=b"<< /Type /Pages /Count %d /Kids [%s] >>" % (len(kids), b" ".join(b"%d 0 R" % k for k in kids))
    out=bytearray(b"%PDF-1.7\n"); offs=[]
    for i,o in enumerate(objs):
        offs.append(len(out)); out+=b"%d 0 obj\n%s\nendobj\n" % (i+1, o)
    x=len(out); out+=b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs)+1)
    for o in offs: out+=b"%010d 00000 n \n" % o
    out+=b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs)+1, x)
    open(path,'wb').write(out)
P=[
 b"BT /F1 0 Tf 1 0 0 rg 100 100 Td (  ) Tj ET",                       # 1 em=0 -> ZeroDivisionError
 b"BT /F1 12 Tf 1 Tr 1 0 0 RG 100 100 Td ( ) Tj ET",                     # 2 stroked whitespace
 b"BT /F1 12 Tf 0 0 1 rg 100 100 Td [( ) -11776 ( )] TJ ET",             # 3 spread whitespace
 b"BT /F1 12 Tf 0 0 1 rg 100 100 Td (\xe4\xf6\x80 \"q\\\\x) Tj ET",      # 4 non-ascii detail, quote, backslash
 b"/Pattern cs /P1 scn 0 0 100 100 re f",                                # 5 pattern tile
 b"/G1 gs 0 0 0 rg 0 0 100 100 re f",                                    # 6 soft mask with colour inside
 b"/SepK cs 1 scn 0 0 100 100 re f /Ix cs 1 sc 0 0 50 50 re f",          # 7 black sep + indexed gray: neutral
 b"/Spot cs 0.5 scn 0 0 100 100 re f",                                    # 8 spot
 b"/IxR cs 1 sc 0 0 100 100 re f",                                        # 9 indexed rgb
 b"0.123456 0.33333 0.7 rg 1.005 2.675 3.333333 4.4444449 re f 0 0 1 0 k 0.1 w 10 10 m 20 20 l S",  # 10 rounding
 b"BT /F1 12 Tf 3 Tr 1 0 0 rg 100 100 Td (Hidden) Tj ET 7 Tr BT /F1 40 Tf 100 100 Td (Clip) Tj ET 0 1 0 rg 0 0 600 600 re f", # 11 clip text
 b"q 0 0 0 0 re W n 1 0 0 rg 0 0 100 100 re f Q 0 0 1 rg 700 700 10 10 re f", # 12 invisible
]
pdf(P,path='edge.pdf')
pdf([b"1 0 0 rg 50 50 20 20 re f BT /F1 12 Tf 0 1 0 rg 60 60 Td (Hi) Tj ET"], path='rot.pdf', rotate=90, trim=b"40 40 300 500")
