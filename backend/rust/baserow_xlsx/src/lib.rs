use std::borrow::Cow;

use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;
use rust_xlsxwriter::{Format, Workbook, Worksheet, XlsxError};

/// Excel holds at most this many UTF-16 code units in one cell.
const MAX_CELL_UTF16_UNITS: usize = 32_767;

fn to_py_err(err: XlsxError) -> PyErr {
    PyValueError::new_err(err.to_string())
}

/// Control characters that XML 1.0 doesn't allow. Tab, newline and carriage
/// return are allowed.
fn is_illegal_xml_char(c: char) -> bool {
    matches!(c, '\u{0}'..='\u{8}' | '\u{b}' | '\u{c}' | '\u{e}'..='\u{1f}')
}

/// Prepares a value for one cell: removes XML-illegal characters, turns "\r\n"
/// and "\r" into "\n" as Excel does (the writer would otherwise store "\r" as
/// "_x000D_", which readers other than Excel show as is), and cuts the text to
/// what fits in one cell without splitting a character.
fn clean_cell_text(value: &str) -> Cow<'_, str> {
    // A string never has more UTF-16 units than UTF-8 bytes.
    if value.len() <= MAX_CELL_UTF16_UNITS
        && !value.chars().any(|c| c == '\r' || is_illegal_xml_char(c))
    {
        return Cow::Borrowed(value);
    }
    let mut text = String::with_capacity(value.len().min(MAX_CELL_UTF16_UNITS * 2));
    let mut units = 0;
    let mut chars = value
        .chars()
        .filter(|&c| !is_illegal_xml_char(c))
        .peekable();
    while let Some(mut c) = chars.next() {
        if c == '\r' {
            if chars.peek() == Some(&'\n') {
                continue;
            }
            c = '\n';
        }
        units += c.len_utf16();
        if units > MAX_CELL_UTF16_UNITS {
            break;
        }
        text.push(c);
    }
    Cow::Owned(text)
}

/// Returns `value` the way `write_sheet` writes it into a cell, for writers
/// that need to produce the same output.
#[pyfunction]
fn cell_text(value: &str) -> String {
    clean_cell_text(value).into_owned()
}

/// Writes one value to a cell. Returns whether a cell was written: the writer
/// leaves out empty values.
fn write_cell(worksheet: &mut Worksheet, row: u32, col: usize, value: &str) -> PyResult<bool> {
    let col = u16::try_from(col)
        .map_err(|_| PyValueError::new_err("A row has more columns than Excel allows."))?;
    let value = clean_cell_text(value);
    if value.is_empty() {
        return Ok(false);
    }
    worksheet.write_string(row, col, value).map_err(to_py_err)?;
    Ok(true)
}

/// Ends a row. The writer leaves out a row with only empty values, so trailing
/// empty rows would go missing from the sheet: a blank first cell keeps the row
/// and the sheet's dimension.
fn end_row(worksheet: &mut Worksheet, row: u32, wrote_cell: bool) -> PyResult<()> {
    if !wrote_cell {
        worksheet
            .write_blank(row, 0, &Format::default())
            .map_err(to_py_err)?;
    }
    Ok(())
}

/// Writes one worksheet to the xlsx file at `path`.
///
/// `rows` is any iterable of rows, each an iterable of `str`. Rows are pulled
/// one at a time and streamed to a temporary file, so memory stays flat. An
/// exception raised while iterating propagates unchanged.
///
/// Every cell is written as text, so a value such as "=1+1" is never stored
/// as a formula. Values are prepared as `cell_text` describes.
///
/// Set `large_file` when the sheet's XML can pass 4 GiB. That stores the file
/// as ZIP64, which some readers other than Excel can't open, so it is off by
/// default; a sheet that turns out too large without it raises an error.
#[pyfunction]
#[pyo3(signature = (path, rows, header=None, sheet_name="Sheet1", large_file=false))]
fn write_sheet(
    py: Python<'_>,
    path: &str,
    rows: &Bound<'_, PyAny>,
    header: Option<Vec<String>>,
    sheet_name: &str,
    large_file: bool,
) -> PyResult<()> {
    let mut workbook = Workbook::new();
    workbook.use_zip_large_file(large_file);
    let worksheet = workbook
        .add_worksheet_with_constant_memory()
        .map_err(to_py_err)?;
    worksheet.set_name(sheet_name).map_err(to_py_err)?;

    let mut row_index: u32 = 0;
    if let Some(header) = header {
        let mut wrote_cell = false;
        for (col, value) in header.iter().enumerate() {
            wrote_cell |= write_cell(worksheet, row_index, col, value)?;
        }
        end_row(worksheet, row_index, wrote_cell)?;
        row_index += 1;
    }

    for row in rows.try_iter()? {
        let mut wrote_cell = false;
        for (col, value) in row?.try_iter()?.enumerate() {
            let value = value?;
            wrote_cell |= write_cell(worksheet, row_index, col, value.extract()?)?;
        }
        end_row(worksheet, row_index, wrote_cell)?;
        row_index += 1;
    }

    // Zipping the file needs no Python objects, so let other threads run.
    py.detach(|| workbook.save(path)).map_err(to_py_err)
}

#[pymodule]
fn baserow_xlsx(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(write_sheet, m)?)?;
    m.add_function(wrap_pyfunction!(cell_text, m)?)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn leaves_clean_text_borrowed() {
        assert!(matches!(clean_cell_text("plain text"), Cow::Borrowed(_)));
    }

    #[test]
    fn turns_carriage_returns_into_newlines() {
        assert_eq!(clean_cell_text("a\r\nb\rc\nd"), "a\nb\nc\nd");
    }

    #[test]
    fn removes_illegal_xml_characters_but_keeps_tabs() {
        assert_eq!(clean_cell_text("a\u{0}b\u{b}c\u{1f}d\te"), "abcd\te");
    }

    #[test]
    fn removed_character_between_carriage_return_and_newline() {
        // The illegal character goes first, so "\r\u{1}\n" is one line break.
        assert_eq!(clean_cell_text("a\r\u{1}\nb"), "a\nb");
    }

    #[test]
    fn cuts_text_to_the_cell_limit() {
        let text = "a".repeat(MAX_CELL_UTF16_UNITS + 10);
        assert_eq!(clean_cell_text(&text).len(), MAX_CELL_UTF16_UNITS);
    }

    #[test]
    fn never_splits_a_surrogate_pair() {
        // Each emoji takes two UTF-16 units, so only 16,383 of them fit.
        let text = "\u{1F600}".repeat(MAX_CELL_UTF16_UNITS);
        let cleaned = clean_cell_text(&text);
        assert_eq!(cleaned.chars().count(), MAX_CELL_UTF16_UNITS / 2);
        assert_eq!(cleaned.encode_utf16().count(), MAX_CELL_UTF16_UNITS - 1);
    }

    #[test]
    fn keeps_text_at_the_limit() {
        let text = "\u{e9}".repeat(MAX_CELL_UTF16_UNITS);
        assert_eq!(clean_cell_text(&text).chars().count(), MAX_CELL_UTF16_UNITS);
    }
}
