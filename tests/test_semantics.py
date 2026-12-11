"""Colour semantics the book corpus never exercises (patterns, soft masks, spots, Indexed, shadings,
text render modes), checked on a generated PDF with one case per page."""

from pathlib import Path

import pymupdf
import pytest

from colorpage_detector.detect import scan_pdf

RESOURCES = """<<
 /Font << /F1 << /Type /Font /Subtype /Type1 /BaseFont /Helvetica >> >>
 /ColorSpace << /Black [/Separation /Black /DeviceCMYK {func}] /Spot [/Separation /Spot#20Orange /DeviceCMYK {func}]
                /GrayIdx [/Indexed /DeviceGray 1 <00FF>] /RgbIdx [/Indexed /DeviceRGB 1 <000000FF0000>]
                /Lab [/Lab << /WhitePoint [0.9505 1 1.089] >>] /CalGray [/CalGray << /WhitePoint [0.9505 1 1.089] >>]
                /CalRGB [/CalRGB << /WhitePoint [0.9505 1 1.089] >>] >>
 /Shading << /ShRgb << /ShadingType 2 /ColorSpace /DeviceRGB /Coords [20 0 180 0]
                       /Function << /FunctionType 2 /Domain [0 1] /C0 [1 0 0] /C1 [0 0 1] /N 1 >> >>
             /ShGray << /ShadingType 2 /ColorSpace /DeviceGray /Coords [20 0 180 0]
                        /Function << /FunctionType 2 /Domain [0 1] /C0 [0] /C1 [1] /N 1 >> >> >>
 /Pattern << /Red {pattern} >>
 /ExtGState << /RedMask << /SMask << /S /Luminosity /G {mask_group} >> >> >>
 /XObject << /GrayIdxImg {gray_idx_img} /RgbIdxImg {rgb_idx_img} /Stencil {stencil} /RgbImg {rgb_img} >>
>>"""

# (content stream, expected sources); [] means gray. Page 200x200, TrimBox [10 10 190 190], MediaBox wider.
CASES = [
    (b"0.5 0.5 0.5 rg 20 20 50 50 re f", []),
    (b"0.5 0.5 0.51 rg 20 20 50 50 re f", ["vector"]),
    (b"1 0 0 rg 192 20 6 50 re f", []),  # inside MediaBox, outside TrimBox
    (b"q 192 20 6 50 re W n 1 0 0 rg 100 20 98 50 re f Q", []),  # raw rect overlaps TrimBox, clip does not
    (b"BT /F1 12 Tf 0.5 0.4 0.4 1 k 20 100 Td (Rich black) Tj ET", ["text"]),
    (b"BT /F1 12 Tf 0.3 0.4 0.4 rg 20 100 Td (   ) Tj ET", []),  # compact whitespace: CPI's text fix recolours it
    (b"BT /F1 12 Tf 2 Tr 0.3 0.4 0.4 rg 0.3 0.4 0.4 RG 20 100 Td ( ) Tj ET", ["text"]),  # stroked whitespace
    (b"BT /F1 12 Tf 0.3 0.4 0.4 rg 20 100 Td [( ) -10000 ( )] TJ ET", ["text"]),  # whitespace spread by TJ
    (b"BT /F1 12 Tf 0.3 0.4 0.4 rg 0 1 -1 0 100 20 Tm [( ) -10000 ( )] TJ ET", ["text"]),  # same, rotated 90 degrees
    (b"BT /F1 12 Tf 0.3 0.4 0.4 rg 0 1 -1 0 100 20 Tm ( ) Tj ET", []),  # compact whitespace, rotated
    (b"BT /F1 12 Tf 3 Tr 1 0 0 rg 20 100 Td (Invisible) Tj ET", []),
    (b"BT /F1 12 Tf 1 Tr 1 0 0 RG 20 100 Td (Stroked) Tj ET", ["text"]),
    (b"BT /F1 12 Tf 7 Tr 20 100 Td (  ) Tj ET 1 0 0 rg 0 0 200 200 re f", []),  # whitespace text clip
    (b"/CalGray cs 0.4 scn 20 20 50 50 re f", []),
    (b"/CalRGB cs 0.4 0.4 0.4 scn 20 20 50 50 re f", []),
    (b"/CalRGB cs 0.4 0.4 0.41 scn 20 20 50 50 re f", ["vector"]),
    (b"/Black cs 1 scn 20 20 50 50 re f", []),
    (b"/Spot cs 1 scn 20 20 50 50 re f", ["vector"]),
    (b"/Lab cs 50 0 0 scn 20 20 50 50 re f", ["vector"]),
    (b"q 50 0 0 50 20 20 cm /GrayIdxImg Do Q", []),
    (b"q 50 0 0 50 20 20 cm /RgbIdxImg Do Q", ["image"]),
    (b"q 1 0 0 rg 50 0 0 50 20 20 cm /Stencil Do Q", ["vector"]),
    (b"q 20 20 160 50 re W n /ShRgb sh Q", ["shading"]),
    (b"q 20 20 160 50 re W n /ShGray sh Q", []),
    (b"/Pattern cs /Red scn 20 20 50 50 re f", ["vector"]),  # pattern cell origin lies outside the TrimBox
    (b"q /RedMask gs 0 g 20 20 50 50 re f Q", []),  # soft-mask content is never painted
    (b"q /RedMask gs 50 0 0 50 20 20 cm /RgbImg Do Q", ["image"]),
]


def build(path: Path) -> None:
    doc = pymupdf.open()

    def obj(source: str, stream: bytes | None = None) -> str:
        xref = doc.get_new_xref()
        doc.update_object(xref, source)
        if stream is not None:
            doc.update_stream(xref, stream)
        return f"{xref} 0 R"

    func = obj("<< /FunctionType 2 /Domain [0 1] /C0 [0 0 0 0] /C1 [0 0.5 1 0] /N 1 >>")
    image = "<< /Type /XObject /Subtype /Image /Width 1 /Height 1 /BitsPerComponent {bpc} {cs} >>"
    resources = RESOURCES.format(
        func=func,
        # Cell drawn at x=-100: outside the page; the pattern still paints the filled rect inside the TrimBox.
        pattern=obj("<< /PatternType 1 /PaintType 1 /TilingType 1 /BBox [0 0 10 10] /XStep 10 /YStep 10 "
                    "/Resources << >> /Matrix [1 0 0 1 -100 0] >>", b"1 0 0 rg 0 0 10 10 re f"),
        mask_group=obj("<< /Type /XObject /Subtype /Form /BBox [0 0 200 200] /Group << /S /Transparency "
                       "/CS /DeviceGray >> >>", b"1 0 0 rg 0 0 200 200 re f"),
        gray_idx_img=obj(image.format(bpc=8, cs="/ColorSpace [/Indexed /DeviceGray 1 <00FF>]"), b"\x01"),
        rgb_idx_img=obj(image.format(bpc=8, cs="/ColorSpace [/Indexed /DeviceRGB 1 <000000FF0000>]"), b"\x01"),
        stencil=obj(image.format(bpc=1, cs="/ImageMask true"), b"\x00"),
        rgb_img=obj(image.format(bpc=8, cs="/ColorSpace /DeviceRGB"), b"\xff\x00\x00"),
    )
    for content, _ in CASES:
        page = doc.new_page(width=200, height=200)
        doc.xref_set_key(page.xref, "TrimBox", "[10 10 190 190]")
        doc.xref_set_key(page.xref, "Resources", " ".join(resources.split()))
        doc.xref_set_key(page.xref, "Contents", obj("<< >>", content))
    doc.save(path)


@pytest.fixture(scope="module")
def verdicts(tmp_path_factory) -> list[dict]:
    pdf = tmp_path_factory.mktemp("cases") / "cases.pdf"
    build(pdf)
    return scan_pdf(pdf.read_bytes())


@pytest.mark.parametrize(("index", "expected"), [(i, e) for i, (_, e) in enumerate(CASES)],
                         ids=[c.decode() for c, _ in CASES])
def test_case(verdicts, index, expected):
    page = verdicts[index]
    assert sorted(page["sources"]) == expected
    assert page["color"] == bool(expected)
