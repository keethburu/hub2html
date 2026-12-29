"""Check XHTML output through hub2html's main template."""

import argparse
import json
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import NotRequired, TypedDict
from xml.sax.saxutils import quoteattr

from saxonche import PySaxonApiError, PySaxonProcessor, PyXsltExecutable

DBK = "http://docbook.org/ns/docbook"
HTML = "http://www.w3.org/1999/xhtml"
CSS = "http://www.w3.org/1996/css"
XML = "http://www.w3.org/XML/1998/namespace"
STRUCTURES = (
    "toc", "acknowledgements", "preface", "chapter", "colophon",
    "appendix", "part", "partintro", "book",
)


class BrowserFixture(TypedDict):
    name: str
    parts: str
    expected: str
    white_space: NotRequired[str]
    use_css_rules: NotRequired[str]
    visible_svg: NotRequired[int]


def hub(content: str, *, language: str | None = "en") -> str:
    language_attribute = "" if language is None else f" xml:lang={quoteattr(language)}"
    return (
        f'<hub xmlns="{DBK}"{language_attribute}>'
        "<info><title>Document metadata</title></info>"
        f"{content}<para>Retained body.</para></hub>"
    )


class TitlePriority(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.temp.cleanup)
        deps = OPTIONS.xslt_util.resolve().as_uri() + "/"
        fixed_catalog = Path(cls.temp.name) / "catalog-fixed.xml"
        absent_functx = (Path(cls.temp.name) / "absent-functx").resolve().as_uri() + "/"
        fixed_catalog.write_text(
            '<catalog xmlns="urn:oasis:names:tc:entity:xmlns:xml:catalog">'
            '<rewriteURI uriStartString="http://transpect.io/xslt-util/" '
            f'rewritePrefix={quoteattr(deps)}/>'
            '<rewriteURI uriStartString="http://www.functx.com/" '
            f'rewritePrefix={quoteattr(absent_functx)}/></catalog>',
            encoding="utf-8",
        )
        cls.processor = PySaxonProcessor(license=False)
        cls.addClassCleanup(cls.processor.__exit__, None, None, None)
        cls.processor.set_catalog_files([str(fixed_catalog)])
        cls.fixed = cls.compile(OPTIONS.source_root, cls.processor)
        cls.baseline_processor = None
        cls.baseline = None
        if OPTIONS.baseline_root:
            baseline_catalog = Path(cls.temp.name) / "catalog-baseline.xml"
            baseline_catalog.write_text(
                '<catalog xmlns="urn:oasis:names:tc:entity:xmlns:xml:catalog">'
                '<rewriteURI uriStartString="http://transpect.io/xslt-util/" '
                f'rewritePrefix={quoteattr(deps)}/>'
                '<rewriteURI uriStartString="http://www.functx.com/" '
                f'rewritePrefix={quoteattr(deps + "functx/")}/></catalog>',
                encoding="utf-8",
            )
            cls.baseline_processor = PySaxonProcessor(license=False)
            cls.addClassCleanup(cls.baseline_processor.__exit__, None, None, None)
            cls.baseline_processor.set_catalog_files([str(baseline_catalog)])
            cls.baseline = cls.compile(OPTIONS.baseline_root, cls.baseline_processor)

    @classmethod
    def compile(cls, root, processor=None):
        # Fail on an ambiguous rule instead of accepting Saxon's recovery choice.
        # This changes no match patterns, priorities, or conversion templates.
        active_processor = processor if processor is not None else cls.processor
        return active_processor.new_xslt30_processor().compile_stylesheet(
            stylesheet_text=(
                '<xsl:stylesheet xmlns:xsl="http://www.w3.org/1999/XSL/Transform" version="3.0">'
                f'<xsl:import href={quoteattr((root / "xsl/hub2html.xsl").resolve().as_uri())}/>'
                '<xsl:mode name="hub2htm-default" on-multiple-match="fail"/>'
                '</xsl:stylesheet>'
            )
        )

    def convert(
        self,
        content: str,
        executable: PyXsltExecutable | None = None,
        *,
        language: str | None = "en",
    ) -> ET.Element:
        executable = executable if executable is not None else self.fixed
        active_processor = (
            self.baseline_processor
            if self.baseline is not None and executable is self.baseline
            else self.processor
        )
        executable.set_global_context_item(
            xdm_item=active_processor.parse_xml(xml_text=hub(content, language=language))
        )
        return ET.fromstring(executable.call_template_returning_string("main"))

    def test_structural_titles(self):
        # The source contract is h1 for every listed structure, both direct and
        # info/title forms, retaining role, language, inline content and text.
        for structure in STRUCTURES:
            for in_info in (False, True):
                with self.subTest(structure=structure, in_info=in_info):
                    title = (
                        '<title role="Heading" xml:lang="de">Kapitel '
                        '<emphasis xml:lang="de">Überschrift</emphasis></title>'
                    )
                    if in_info:
                        title = f'<info>{title}</info>'
                    output = self.convert(f'<{structure}>{title}</{structure}>')
                    headings = output.findall(f'.//{{{HTML}}}h1')
                    self.assertEqual(len(headings), 1)
                    heading = headings[0]
                    self.assertEqual(''.join(heading.itertext()), 'Kapitel Überschrift')
                    self.assertEqual(heading.get('class'), 'Heading')
                    self.assertEqual(heading.get(f'{{{XML}}}lang'), 'de')
                    self.assertTrue(heading.get('id', '').startswith('hd-'))
                    self.assertEqual(heading.get('title'), 'Kapitel  Überschrift')
                    emphasis = heading.find(f'{{{HTML}}}em')
                    self.assertIsNotNone(emphasis)
                    self.assertEqual(emphasis.get(f'{{{XML}}}lang'), 'de')
                    self.assertEqual(emphasis.text, 'Überschrift')

    def test_empty_titles_still_suppressed(self):
        for structure in STRUCTURES:
            for in_info in (False, True):
                with self.subTest(structure=structure, in_info=in_info):
                    title = '<title> </title>'
                    if in_info:
                        title = f'<info>{title}</info>'
                    output = self.convert(f'<{structure}>{title}</{structure}>')
                    self.assertEqual(output.findall(f'.//{{{HTML}}}h1'), [])
                    self.assertIn('Retained body.', ''.join(output.itertext()))

    def test_metadata_title_still_metadata(self):
        output = self.convert('')
        # Document metadata stays in the head rather than becoming a heading.
        self.assertEqual(output.find(f'{{{HTML}}}head/{{{HTML}}}title').text, 'Document metadata')
        self.assertEqual(output.findall(f'.//{{{HTML}}}h1'), [])
        self.assertIn('Retained body.', ''.join(output.itertext()))

    def test_section_depth_unchanged(self):
        output = self.convert(
            '<section><title>First</title><section><info><title>Second</title></info>'
            '</section></section>'
        )
        self.assertEqual(output.find(f'.//{{{HTML}}}h1').text, 'First')
        self.assertEqual(output.find(f'.//{{{HTML}}}h2').text, 'Second')

    def test_html_root_uses_source_language(self) -> None:
        for language in ("fr-CA", "ja", None):
            with self.subTest(language=language):
                output = self.convert("", language=language)
                self.assertEqual(output.get("lang"), language)
                self.assertNotIn(f"{{{XML}}}lang", output.attrib)

    def test_part_chapter_section_depth_unchanged(self) -> None:
        output = self.convert(
            "<part><title>Part</title><chapter><info><title>Chapter</title></info>"
            "<section><title>First</title><section><info><title>Second</title></info>"
            "</section></section></chapter></part>"
        )
        body = output.find(f"{{{HTML}}}body")
        assert body is not None
        heading_tags = {f"{{{HTML}}}h{level}" for level in range(1, 7)}
        headings = [
            (element.tag.removeprefix(f"{{{HTML}}}"), element.text)
            for element in body.iter()
            if element.tag in heading_tags
        ]
        self.assertEqual(
            headings,
            [("h1", "Part"), ("h1", "Chapter"), ("h1", "First"), ("h2", "Second")],
        )

    def test_unstyled_abstract_keeps_text(self) -> None:
        output = self.convert(
            "<chapter><info><abstract><para>Retained abstract text.</para>"
            "</abstract></info></chapter>"
        )
        paragraphs = output.findall(f"{{{HTML}}}body//{{{HTML}}}p")
        self.assertIn(
            "Retained abstract text.", [paragraph.text for paragraph in paragraphs]
        )

    def test_subtitle_class_normalization(self) -> None:
        output = self.convert(
            '<chapter><info><subtitle role="Sub.Title:Marked">A subtitle</subtitle></info></chapter>'
        )
        subtitle = output.find(f"{{{HTML}}}body//{{{HTML}}}p")
        assert subtitle is not None
        self.assertEqual(subtitle.text, "A subtitle")
        self.assertEqual(subtitle.get("class"), "Sub_Title_Marked")

    def test_author_othername_spacing(self) -> None:
        output = self.convert(
            "<chapter><info><authorgroup>"
            "<author><personname><othername>Ada</othername><surname>Lovelace</surname></personname></author>"
            "<author><personname><firstname>Ada</firstname><othername>M.</othername>"
            "<surname>Lovelace</surname></personname></author>"
            "<author><personname><firstname>Ada</firstname><surname>Lovelace</surname>"
            "<othername>Byron</othername></personname></author>"
            "</authorgroup></info></chapter>"
        )
        authors = output.findall(f'.//{{{HTML}}}p[@class="author"]')
        self.assertEqual(
            ["".join(author.itertext()) for author in authors],
            ["Ada Lovelace", "Ada M. Lovelace", "Ada Lovelace Byron"],
        )
        self.assertEqual(output.findall(f".//{{{DBK}}}othername"), [])

    def test_author_name_empty_parts_keep_upstream_separators(self) -> None:
        executable = self.fixed.clone()
        executable.set_property("!indent", "no")
        for parts, expected in (
            (
                "<othername/><firstname>Ada</firstname><surname>Lovelace</surname>",
                " Ada Lovelace",
            ),
            (
                "<firstname>Ada</firstname><othername/><surname>Lovelace</surname>",
                "Ada  Lovelace",
            ),
            (
                "<firstname>Ada</firstname><surname>Lovelace</surname><othername/>",
                "Ada Lovelace ",
            ),
        ):
            with self.subTest(parts=parts):
                output = self.convert(
                    f"<chapter><info><author><personname>{parts}</personname></author></info></chapter>",
                    executable,
                )
                author = output.find(f'.//{{{HTML}}}p[@class="author"]')
                assert author is not None
                self.assertEqual("".join(author.itertext()), expected)

    def test_revision_author_uses_metadata_spacing(self) -> None:
        output = self.convert(
            "<chapter><info><revhistory><revision><date>2026-01-01</date>"
            "<author><personname><firstname>Ada</firstname><othername>M.</othername>"
            "<surname>Lovelace</surname></personname></author>"
            "</revision></revhistory></info></chapter>"
        )
        author = output.find(f'.//{{{DBK}}}revision/{{{HTML}}}p[@class="author"]')
        assert author is not None
        self.assertEqual("".join(author.itertext()), "Ada M. Lovelace")

    def test_author_name_keeps_authored_separators(self) -> None:
        executable = self.fixed.clone()
        executable.set_property("!indent", "no")
        # Upstream appends one structural space; it does not deduplicate authored
        # separators or look through descendants to guess their rendered edges.
        for parts, expected in (
            (
                "<othername>M.&#xA0;</othername><surname>Lovelace</surname>",
                "M.\u00a0 Lovelace",
            ),
            (
                "<othername>M.</othername><surname>&#xA0;Lovelace</surname>",
                "M. \u00a0Lovelace",
            ),
            (
                "<firstname>Ada&#x202F;</firstname><othername>M.</othername>",
                "Ada\u202f M.",
            ),
            ("<othername>M.</othername> <surname>Lovelace</surname>", "M.  Lovelace"),
            ("<othername>John</othername><lineage>, Jr.</lineage>", "John , Jr."),
        ):
            with self.subTest(parts=parts):
                output = self.convert(
                    f"<chapter><info><author><personname>{parts}</personname></author></info></chapter>",
                    executable,
                )
                author = output.find(f'.//{{{HTML}}}p[@class="author"]')
                assert author is not None
                self.assertEqual("".join(author.itertext()), expected)

    def test_author_separators_do_not_depend_on_css(self) -> None:
        executable = self.fixed.clone()
        executable.set_property("!indent", "no")
        for enabled in ("yes", "no"):
            executable.set_parameter(
                "use-css-rules", self.processor.make_string_value(enabled)
            )
            for display in ("none", "inline"):
                with self.subTest(enabled=enabled, display=display):
                    output = self.convert(
                        f'<info xmlns:css="{CSS}"><css:rules>'
                        '<css:rule name="styled-name" css:display="none"/>'
                        "</css:rules></info>"
                        f'<chapter xmlns:css="{CSS}"><info><author><personname>'
                        "<firstname>Ada</firstname>"
                        f'<othername role="styled-name" css:display="{display}"> M. </othername>'
                        "<surname>Lovelace</surname></personname></author></info></chapter>",
                        executable,
                    )
                    author = output.find(f'.//{{{HTML}}}p[@class="author"]')
                    assert author is not None
                    # No fake CSS renderer: both styled variants retain identical
                    # source text and structural separators in serialized XHTML.
                    self.assertEqual("".join(author.itertext()), "Ada  M.  Lovelace")
                    styled = author.find(f'{{{HTML}}}span[@class="styled-name"]')
                    assert styled is not None
                    self.assertEqual(styled.get("style"), f"display: {display}")

    def test_author_name_spacing_around_inline_glyphs(self) -> None:
        executable = self.fixed.clone()
        executable.set_property("!indent", "no")
        svg = "http://www.w3.org/2000/svg"
        glyph = (
            "<inlinemediaobject><imageobject><imagedata>"
            f'<svg xmlns="{svg}" viewBox="0 0 3 4"><path d="M0 0h3v4H0z"/></svg>'
            "</imagedata></imageobject></inlinemediaobject>"
        )
        output = self.convert(
            "<chapter><info><author><personname><honorific>Dr.</honorific>"
            f"<firstname>{glyph}</firstname><surname>Lovelace</surname>"
            f"<othername>{glyph}</othername><lineage>, Jr.</lineage>"
            "</personname></author></info></chapter>",
            executable,
        )
        author = output.find(f'.//{{{HTML}}}p[@class="author"]')
        assert author is not None
        self.assertEqual(author.text, "Dr. ")
        self.assertEqual(
            [element.tail for element in author.findall(f"{{{svg}}}svg")],
            [" Lovelace ", " "],
        )
        self.assertEqual(author.findtext(f"{{{DBK}}}lineage"), ", Jr.")

    def test_author_name_spacing_uses_inline_image_reference(self) -> None:
        executable = self.fixed.clone()
        executable.set_property("!indent", "no")
        for overwrite, prefix in (("no", ""), ("yes", "./")):
            executable.set_parameter(
                "overwrite-image-paths", self.processor.make_string_value(overwrite)
            )
            for fileref, expected in (
                ("", "M.\u00a0 Lovelace , Jr."),
                ("glyph.png", "M.\u00a0 Lovelace , Jr."),
            ):
                with self.subTest(overwrite=overwrite, fileref=fileref):
                    media = (
                        "<inlinemediaobject><imageobject>"
                        f'<imagedata fileref="{fileref}"/>'
                        "</imageobject></inlinemediaobject>"
                    )
                    output = self.convert(
                        "<chapter><info><author><personname>"
                        f"<othername>M.&#xA0;{media}</othername>"
                        f"<surname>Lovelace</surname><lineage>{media}, Jr.</lineage>"
                        "</personname></author></info></chapter>",
                        executable,
                    )
                    author = output.find(f'.//{{{HTML}}}p[@class="author"]')
                    assert author is not None
                    images = author.findall(f".//{{{HTML}}}img")
                    self.assertEqual(
                        [image.get("src") for image in images], [prefix + fileref] * 2
                    )
                    self.assertEqual("".join(author.itertext()), expected)

    def test_author_name_preserves_tabs_and_breaks(self) -> None:
        executable = self.fixed.clone()
        executable.set_property("!indent", "no")
        for marker, tag, text in (("<tab/>", "span", "\t"), ("<br/>", "br", None)):
            for left, right in ((marker, ""), ("", marker)):
                with self.subTest(marker=marker, before_boundary=bool(left)):
                    output = self.convert(
                        "<chapter><info><author><personname>"
                        f"<othername>M.{left}</othername>"
                        f"<surname>{right}Lovelace</surname>"
                        "</personname></author></info></chapter>",
                        executable,
                    )
                    author = output.find(f'.//{{{HTML}}}p[@class="author"]')
                    assert author is not None
                    separator = author.find(f"{{{HTML}}}{tag}")
                    assert separator is not None
                    self.assertEqual(
                        (author.text, separator.text, separator.tail),
                        (
                            "M." if left else "M. ",
                            text,
                            " Lovelace" if left else "Lovelace",
                        ),
                    )

    def test_prose_names_keep_existing_spacing(self) -> None:
        output = self.convert(
            "<para><personname><othername>d\u2019</othername>"
            "<surname>Artagnan</surname></personname></para>"
            "<para><personname><firstname>Ada&#xA0;</firstname>"
            "<surname>Lovelace</surname></personname></para>"
            "<para><author><personname><othername>d\u2019</othername>"
            "<surname>Artagnan</surname></personname></author></para>"
            "<para><author><personname><firstname>Ada&#xA0;</firstname>"
            "<surname>Lovelace</surname></personname></author></para>"
        )
        paragraphs = output.findall(f"{{{HTML}}}body/{{{HTML}}}p")
        expected = ["d\u2019Artagnan", "Ada\u00a0 Lovelace"]
        self.assertEqual(
            ["".join(paragraph.itertext()) for paragraph in paragraphs[:2]], expected
        )
        inline = output.findall(
            f'{{{HTML}}}body/{{{HTML}}}p/{{{HTML}}}p[@class="author"]'
        )
        self.assertEqual(["".join(author.itertext()) for author in inline], expected)

    def test_author_othername_keeps_inline_formatting(self) -> None:
        output = self.convert(
            "<chapter><info><author><personname><firstname>Ada</firstname>"
            f'<othername xmlns:css="{CSS}" xml:lang="ja" role="Name:Alternate" '
            'css:color="red" css:font-style="italic">花子</othername>'
            "<surname>Yamada</surname></personname></author></info></chapter>"
        )
        author = output.find(f'.//{{{HTML}}}p[@class="author"]')
        self.assertEqual("".join(author.itertext()), "Ada 花子 Yamada")
        alternate = author.find(f"{{{HTML}}}span")
        self.assertIsNotNone(alternate)
        self.assertEqual(alternate.get(f"{{{XML}}}lang"), "ja")
        self.assertEqual(alternate.get("class"), "Name_Alternate")
        self.assertEqual(alternate.get("style"), "color: red")
        self.assertEqual(alternate.findtext(f"{{{HTML}}}i"), "花子")
        self.assertEqual(alternate.tail, " Yamada")

    def test_bibliomixed_othername_preserves_punctuation(self) -> None:
        output = self.convert(
            "<bibliography><bibliomixed><othername>Byron</othername>, "
            "<citetitle>Memoirs</citetitle></bibliomixed></bibliography>"
        )
        entry = output.find(f'.//{{{HTML}}}div[@class="bibliography"]/{{{HTML}}}p')
        self.assertEqual("".join(entry.itertext()), "Byron, Memoirs")

    def test_endnote_bibliography_keeps_author_spacing(self) -> None:
        output = self.convert(
            "<para>Reference<footnote><bibliolist><biblioentry>"
            "<author><personname><firstname>Ada</firstname><surname>Lovelace</surname>"
            "</personname></author></biblioentry></bibliolist></footnote></para>"
        )
        author = output.find(
            f'.//{{{HTML}}}dd[@class="endnote-text"]//{{{HTML}}}p[@class="author"]'
        )
        assert author is not None
        self.assertEqual("".join(author.itertext()), "Ada Lovelace")

    def test_cooked_bibliography_preserves_nested_name_punctuation(self) -> None:
        executable = self.fixed.clone()
        executable.set_property("!indent", "no")
        author = (
            "<biblioset><author><personname><othername>d\u2019</othername>"
            "<surname>Artagnan</surname></personname></author></biblioset>"
        )
        cases = (
            (f"<bibliomixed>{author}, Memoirs</bibliomixed>", f"{{{HTML}}}p"),
            (
                f"<biblioentry><bibliomset>{author}, Memoirs</bibliomset>"
                "</biblioentry>",
                f"{{{DBK}}}biblioentry/{{{DBK}}}bibliomset",
            ),
        )
        for source, path in cases:
            with self.subTest(source=source):
                output = self.convert(
                    f"<bibliography>{source}</bibliography>", executable
                )
                entry = output.find(f'.//{{{HTML}}}div[@class="bibliography"]/{path}')
                assert entry is not None
                self.assertEqual(
                    "".join(entry.itertext()).strip(), "d\u2019Artagnan, Memoirs"
                )


    def test_pristine_baseline_negative_control(self):
        if self.baseline is None:
            self.skipTest('pass --baseline-root to reproduce the pristine ambiguity')
        with self.assertRaisesRegex(PySaxonApiError, 'XTDE0540'):
            self.convert('<chapter><info><title>Chapter heading</title></info></chapter>', self.baseline)
        # Establish that the baseline compiles and converts unrelated cases.
        output = self.convert('', self.baseline)
        self.assertEqual(output.find(f'{{{HTML}}}head/{{{HTML}}}title').text, 'Document metadata')

    def test_css_atts2wrap_has_no_path_helper_import(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            trimmed_deps = tmp_path / "xslt-util"
            trimmed_deps.mkdir()
            for child in OPTIONS.xslt_util.resolve().iterdir():
                if child.name != "functx":
                    (trimmed_deps / child.name).symlink_to(child)
            catalog = tmp_path / "no-functx-catalog.xml"
            catalog.write_text(
                '<catalog xmlns="urn:oasis:names:tc:entity:xmlns:xml:catalog">'
                '<rewriteURI uriStartString="http://transpect.io/xslt-util/" '
                f'rewritePrefix={quoteattr(trimmed_deps.as_uri() + "/")}/>'
                '<rewriteURI uriStartString="http://www.functx.com/" '
                f'rewritePrefix={quoteattr((tmp_path / "absent-functx").as_uri() + "/")}/>'
                "</catalog>",
                encoding="utf-8",
            )
            with PySaxonProcessor(license=False) as proc:
                proc.set_catalog_files([str(catalog)])
                compiler = proc.new_xslt30_processor()
                css_wrap = OPTIONS.source_root / "xsl/css-atts2wrap.xsl"
                compiler.compile_stylesheet(stylesheet_file=str(css_wrap))
                hub2html = compiler.compile_stylesheet(
                    stylesheet_file=str(OPTIONS.source_root / "xsl/hub2html.xsl")
                )
                hub2html.set_global_context_item(
                    xdm_item=proc.parse_xml(
                        xml_text=hub(
                            f'<para xmlns:css="{CSS}">'
                            '<phrase css:font-style="italic" css:font-weight="bold" css:color="#123456">'
                            "Styled</phrase></para>"
                        )
                    )
                )
                output = ET.fromstring(hub2html.call_template_returning_string("main"))
                italic = output.find(f".//{{{HTML}}}i")
                bold = output.find(f".//{{{HTML}}}b")
                self.assertIsNotNone(italic)
                self.assertIsNotNone(bold)
                self.assertEqual("".join(italic.itertext()), "Styled")
                styled_nodes = [
                    el for el in output.iter() if "color: #123456" in el.get("style", "")
                ]
                self.assertTrue(styled_nodes)
                if OPTIONS.baseline_root:
                    with self.assertRaises(PySaxonApiError):
                        compiler.compile_stylesheet(
                            stylesheet_file=str(OPTIONS.baseline_root / "xsl/css-atts2wrap.xsl")
                        )

    def test_spanning_cals_table_preserves_four_column_thirteen_cell_grid(self) -> None:
        table_xml = (
            '<informaltable><tgroup cols="4">'
            '<colspec colnum="1" colname="c1" colwidth="75pt"/>'
            '<colspec colnum="2" colname="c2" colwidth="75pt"/>'
            '<colspec colnum="3" colname="c3" colwidth="75pt"/>'
            '<colspec colnum="4" colname="c4" colwidth="75pt"/>'
            "<thead><row>"
            '<entry namest="c1" nameend="c2"><para>HeadWide</para></entry>'
            '<entry colname="c3"><para>HeadThree</para></entry>'
            '<entry colname="c4"><para>HeadFour</para></entry>'
            "</row></thead>"
            "<tbody>"
            "<row>"
            '<entry colname="c1" morerows="1"><para>Tall</para></entry>'
            '<entry colname="c2"><para>Plain</para></entry>'
            '<entry namest="c3" nameend="c4" morerows="1"><para>Block</para></entry>'
            "</row>"
            '<row><entry colname="c2"><para>Middle</para></entry></row>'
            "<row>"
            '<entry colname="c1"><para>Left</para></entry>'
            '<entry colname="c2" morerows="1"><para>Deep</para></entry>'
            '<entry colname="c3"><para>Third</para></entry>'
            '<entry colname="c4"><para>Fourth</para></entry>'
            "</row>"
            "<row>"
            '<entry colname="c1"><para>Last</para></entry>'
            '<entry namest="c3" nameend="c4"><para>Wide</para></entry>'
            "</row>"
            "</tbody></tgroup></informaltable>"
        )
        output = self.convert(table_xml)
        table = output.find(f".//{{{HTML}}}table")
        self.assertIsNotNone(table)
        rows = table.findall(f".//{{{HTML}}}tr")
        self.assertEqual(len(rows), 5)
        cells = [
            cell
            for row in rows
            for cell in row
            if cell.tag in (f"{{{HTML}}}th", f"{{{HTML}}}td")
        ]
        texts = ["".join(cell.itertext()).strip() for cell in cells]
        expected_texts = [
            "HeadWide", "HeadThree", "HeadFour",
            "Tall", "Plain", "Block",
            "Middle",
            "Left", "Deep", "Third", "Fourth",
            "Last", "Wide",
        ]
        self.assertEqual(texts, expected_texts)
        self.assertTrue(all(texts))
        grid: list[list[str | None]] = [[None] * 4 for _ in range(5)]
        for r, row in enumerate(rows):
            col = 0
            for cell in row:
                if cell.tag not in (f"{{{HTML}}}th", f"{{{HTML}}}td"):
                    continue
                while col < 4 and grid[r][col] is not None:
                    col += 1
                colspan = int(cell.get("colspan", "1"))
                rowspan = int(cell.get("rowspan", "1"))
                self.assertLessEqual(col + colspan, 4)
                self.assertLessEqual(r + rowspan, 5)
                label = "".join(cell.itertext()).strip()
                for rr in range(r, r + rowspan):
                    for cc in range(col, col + colspan):
                        self.assertIsNone(grid[rr][cc])
                        grid[rr][cc] = label
                col += colspan
        self.assertTrue(all(slot is not None for row in grid for slot in row))
        self.assertEqual(grid[0], ["HeadWide", "HeadWide", "HeadThree", "HeadFour"])
        self.assertEqual(grid[1], ["Tall", "Plain", "Block", "Block"])
        self.assertEqual(grid[2], ["Tall", "Middle", "Block", "Block"])
        self.assertEqual(grid[3], ["Left", "Deep", "Third", "Fourth"])
        self.assertEqual(grid[4], ["Last", "Deep", "Wide", "Wide"])

    def test_browser_spacing_fixtures(self) -> None:
        """Generate real converter output; browser_spacing.mjs checks its layout."""
        # This is a checked-in test table, not a public input interface.
        fixtures: list[BrowserFixture] = json.loads(
            Path(__file__).with_name("browser_spacing.json").read_text(encoding="utf-8")
        )
        manifest: list[dict[str, object]] = []
        for fixture in fixtures:
            with self.subTest(name=fixture["name"]):
                executable = self.fixed.clone()
                executable.set_property("!indent", "no")
                executable.set_parameter(
                    "use-css-rules",
                    self.processor.make_string_value(
                        fixture.get("use_css_rules", "yes")
                    ),
                )
                output = self.convert(
                    f'<info xmlns:css="{CSS}"><css:rules>'
                    '<css:rule name="hidden-name" css:display="none"/>'
                    "</css:rules></info>"
                    f'<chapter xmlns:css="{CSS}"><info><author><personname>'
                    f"{fixture['parts']}</personname></author></info></chapter>",
                    executable,
                )
                authors = output.findall(f'.//{{{HTML}}}p[@class="author"]')
                self.assertEqual(len(authors), 1)
                # Apply the whitespace environment after conversion, as an EPUB
                # reader or consuming stylesheet would. Do not normalize text.
                authors[0].set(
                    "style", f"white-space: {fixture.get('white_space', 'normal')}"
                )
                if OPTIONS.browser_output:
                    OPTIONS.browser_output.mkdir(parents=True, exist_ok=True)
                    path = OPTIONS.browser_output / f"{fixture['name']}.xhtml"
                    ET.ElementTree(output).write(
                        path, encoding="utf-8", xml_declaration=True
                    )
                    manifest.append({**fixture, "url": path.resolve().as_uri()})
        if OPTIONS.browser_output:
            (OPTIONS.browser_output / "manifest.json").write_text(
                json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
            )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--xslt-util", type=Path, required=True)
    parser.add_argument(
        "--source-root", type=Path, default=Path(__file__).resolve().parents[1]
    )
    parser.add_argument("--baseline-root", type=Path)
    parser.add_argument(
        "--browser-output", type=Path, help="export fixtures for browser_spacing.mjs"
    )
    OPTIONS = parser.parse_args()
    unittest.main(argv=[__file__], verbosity=2)
