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
        catalog = Path(cls.temp.name) / "catalog.xml"
        deps = OPTIONS.xslt_util.resolve().as_uri() + "/"
        catalog.write_text(
            '<catalog xmlns="urn:oasis:names:tc:entity:xmlns:xml:catalog">'
            '<rewriteURI uriStartString="http://transpect.io/xslt-util/" '
            f'rewritePrefix={quoteattr(deps)}/>'
            '<rewriteURI uriStartString="http://www.functx.com/" '
            f'rewritePrefix={quoteattr(deps + "functx/")}/></catalog>',
            encoding="utf-8",
        )
        cls.processor = PySaxonProcessor(license=False)
        cls.addClassCleanup(cls.processor.__exit__, None, None, None)
        cls.processor.set_catalog_files([str(catalog)])
        cls.fixed = cls.compile(OPTIONS.source_root)
        cls.baseline = cls.compile(OPTIONS.baseline_root) if OPTIONS.baseline_root else None

    @classmethod
    def compile(cls, root):
        # Fail on an ambiguous rule instead of accepting Saxon's recovery choice.
        # This changes no match patterns, priorities, or conversion templates.
        return cls.processor.new_xslt30_processor().compile_stylesheet(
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
        params: dict[str, str] | None = None,
    ) -> ET.Element:
        if executable is None:
            executable = self.fixed.clone() if params else self.fixed
        if params:
            for name, value in params.items():
                executable.set_parameter(name, self.processor.make_string_value(value))
        executable.set_global_context_item(
            xdm_item=self.processor.parse_xml(xml_text=hub(content, language=language))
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

    # Original synthetic note-layout fixtures, dedicated to the public domain under CC0-1.0.
    def test_notes_default_mode_unchanged(self) -> None:
        source = (
            '<chapter><info><title>Chapter One</title></info>'
            '<para>Alpha<footnote xml:id="fn-1"><para>'
            '<phrase role="hub:identifier">1</phrase> First footnote.</para></footnote>'
            ' and <footnote role="endnote" xml:id="en-1"><para>'
            '<phrase role="hub:identifier">i</phrase> First endnote.</para></footnote>.</para>'
            '</chapter>'
        )
        output = self.convert(source)
        self.assertEqual(output.findall(f'.//{{{HTML}}}div[@class="BC_footnotes"]'), [])
        endnotes = output.findall(f'.//{{{HTML}}}div[@class="BC_endnotes"]')
        self.assertEqual(len(endnotes), 1)
        heading = endnotes[0].find(f'{{{HTML}}}h1')
        assert heading is not None
        self.assertEqual(heading.text, "Endnoten")
        self.assertEqual(len(endnotes[0].findall(f'.//{{{HTML}}}dt')), 2)

    def test_per_note_kind_chapter_footnotes_and_doc_endnotes(self) -> None:
        source = (
            '<chapter><info><title>Chapter One</title></info>'
            '<section><title>Sub One</title>'
            '<para>Alpha<footnote xml:id="fn-1"><para>'
            '<phrase role="hub:identifier">1</phrase> Note one.</para></footnote>'
            ' ref <link linkend="fn-1"><phrase>1</phrase></link>'
            ' end<footnote role="endnote" xml:id="en-1"><para>'
            '<phrase role="hub:identifier">i</phrase> End one.</para></footnote>'
            ' ref <link linkend="en-1"><phrase>i</phrase></link>.</para>'
            '</section></chapter>'
            '<chapter><info><title>Chapter Two</title></info>'
            '<para>Beta<footnote xml:id="fn-2"><para>'
            '<phrase role="hub:identifier">2</phrase> Note two.</para></footnote>'
            ' end<footnote role="endnote" xml:id="en-2"><para>'
            '<phrase role="hub:identifier">ii</phrase> End two.</para></footnote>.</para>'
            '</chapter>'
        )
        output = self.convert(source, params={"per-note-kind": "yes"})
        body = output.find(f'{{{HTML}}}body')
        assert body is not None
        children = list(body)
        chapter_indices = [
            i for i, el in enumerate(children)
            if (el.tag == f'{{{HTML}}}h1' or el.find(f'{{{HTML}}}h1') is not None)
            and "".join(el.itertext()).strip().startswith("Chapter ")
        ]
        sub_indices = [
            i for i, el in enumerate(children)
            if el.tag == f'{{{HTML}}}h1' and "".join(el.itertext()).strip() == "Sub One"
        ]
        fn_indices = [i for i, el in enumerate(children) if el.tag == f'{{{HTML}}}div' and el.get('class') == 'BC_footnotes']
        en_indices = [i for i, el in enumerate(children) if el.tag == f'{{{HTML}}}div' and el.get('class') == 'BC_endnotes']
        self.assertEqual(len(chapter_indices), 2)
        self.assertEqual(len(sub_indices), 1)
        self.assertEqual(len(fn_indices), 2)
        self.assertEqual(len(en_indices), 1)
        # Chapter 1 footnotes appear after its nested section and before Chapter 2; Chapter 2 footnotes before document endnotes.
        self.assertTrue(chapter_indices[0] < sub_indices[0] < fn_indices[0] < chapter_indices[1] < fn_indices[1] < en_indices[0])
        # Headingless separator with accessible region labels, no hardcoded German heading.
        self.assertNotIn("Endnoten", "".join(body.itertext()))
        fn_div_1 = children[fn_indices[0]]
        self.assertEqual(fn_div_1.get("role"), "region")
        self.assertEqual(fn_div_1.get("aria-label"), "Footnotes")
        self.assertIsNotNone(fn_div_1.find(f'{{{HTML}}}hr'))
        self.assertEqual(fn_div_1.findall(f'{{{HTML}}}h1') + fn_div_1.findall(f'{{{HTML}}}h2'), [])
        en_div = children[en_indices[0]]
        self.assertEqual(en_div.get("role"), "region")
        self.assertEqual(en_div.get("aria-label"), "Endnotes")
        self.assertIsNotNone(en_div.find(f'{{{HTML}}}hr'))
        self.assertEqual(
            [dt.get("id") for dt in fn_div_1.findall(f'.//{{{HTML}}}dt')],
            ["fn-1"],
        )
        self.assertEqual(
            [dt.get("id") for dt in en_div.findall(f'.//{{{HTML}}}dt')],
            ["en-1", "en-2"],
        )
        # Primary callouts and repeated links both target the preserved note IDs.
        hrefs = [a.get("href") for a in body.findall(f'.//{{{HTML}}}a')]
        self.assertGreaterEqual(hrefs.count("#fn-1"), 2)
        self.assertGreaterEqual(hrefs.count("#en-1"), 2)
        # Backlinks point to callout spans and dd carries no invalid ARIA role.
        callout_ids = {el.get("id") for el in body.findall(f'.//{{{HTML}}}span[@id]')}
        for dt in body.findall(f'.//{{{HTML}}}dt'):
            back = dt.find(f'{{{HTML}}}a')
            assert back is not None
            self.assertIn(back.get("href", "").removeprefix("#"), callout_ids)
        for dd in body.findall(f'.//{{{HTML}}}dd'):
            self.assertIsNone(dd.get("role"))
            self.assertFalse(any("hub2htm" in k for k in dd.attrib))
        fn1_dd = fn_div_1.find(f'.//{{{HTML}}}dd[@class="footnote-text"]')
        assert fn1_dd is not None
        self.assertEqual("".join(fn1_dd.itertext()).strip(), "Note one.")

    def test_per_note_kind_unchaptered_footnotes_before_endnotes(self) -> None:
        source = (
            '<para>Solo<footnote xml:id="u-fn"><para>'
            '<phrase role="hub:identifier">1</phrase> Solo fn.</para></footnote>'
            ' and <footnote role="endnote" xml:id="u-en"><para>'
            '<phrase role="hub:identifier">i</phrase> Solo en.</para></footnote>.</para>'
        )
        output = self.convert(source, params={"per-note-kind": "yes"})
        body = output.find(f'{{{HTML}}}body')
        assert body is not None
        classes = [el.get("class") for el in body if el.tag == f'{{{HTML}}}div']
        self.assertEqual(classes, ["BC_footnotes", "BC_endnotes"])
        self.assertNotIn("Endnoten", "".join(body.itertext()))

    def test_per_note_kind_section_endnotes_and_optional_headings(self) -> None:
        source = (
            '<chapter><info><title>Part A</title></info>'
            '<para>Text<footnote><para><phrase role="hub:identifier">1</phrase> Fn A.</para></footnote>'
            '<footnote role="endnote"><para><phrase role="hub:identifier">i</phrase> En A.</para></footnote>.</para>'
            '</chapter>'
            '<chapter><info><title>Part B</title></info>'
            '<para>Text<footnote role="endnote"><para><phrase role="hub:identifier">i</phrase> En B.</para></footnote>.</para>'
            '</chapter>'
        )
        output = self.convert(
            source,
            params={
                "per-note-kind": "yes",
                "endnote-placement": "sectEnd",
                "headline-footnotes": "Footnotes",
                "headline-endnotes": "Notes",
            },
        )
        body = output.find(f'{{{HTML}}}body')
        assert body is not None
        sequence = []
        for el in body:
            if el.tag == f'{{{HTML}}}h1' or el.find(f'{{{HTML}}}h1') is not None:
                sequence.append(("h1", ""))
            elif el.tag == f'{{{HTML}}}div' and el.get('class') in ('BC_footnotes', 'BC_endnotes'):
                sequence.append(("div", el.get('class', '')))
        self.assertEqual(
            sequence,
            [
                ("h1", ""),
                ("div", "BC_footnotes"),
                ("div", "BC_endnotes"),
                ("h1", ""),
                ("div", "BC_endnotes"),
            ],
        )
        fn_head = body.find(f'.//{{{HTML}}}div[@class="BC_footnotes"]/{{{HTML}}}h2')
        en_head = body.find(f'.//{{{HTML}}}div[@class="BC_endnotes"]/{{{HTML}}}h2')
        assert fn_head is not None and en_head is not None
        self.assertEqual(fn_head.text, "Footnotes")
        self.assertEqual(en_head.text, "Notes")

    def test_per_note_kind_html5_sections_and_identifier_fallback(self) -> None:
        source = (
            '<chapter><info><title>HTML5 Chapter</title></info>'
            '<para>Plain<footnote><para>Unnumbered fn.</para></footnote>'
            '<footnote role="endnote"><para>Unnumbered en.</para></footnote>.</para>'
            '</chapter>'
        )
        output = self.convert(
            source,
            params={"per-note-kind": "yes", "target": "HTML5"},
        )
        section = output.find(f'.//{{{HTML}}}section[@class="chapter"]')
        assert section is not None
        fn_div = section.find(f'{{{HTML}}}div[@class="BC_footnotes"]')
        assert fn_div is not None
        self.assertEqual("".join(fn_div.find(f'.//{{{HTML}}}dt/{{{HTML}}}a').itertext()).strip(), "1")
        en_div = output.find(f'.//{{{HTML}}}body/{{{HTML}}}div[@class="BC_endnotes"]')
        assert en_div is not None
        self.assertEqual("".join(en_div.find(f'.//{{{HTML}}}dt/{{{HTML}}}a').itertext()).strip(), "1")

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
