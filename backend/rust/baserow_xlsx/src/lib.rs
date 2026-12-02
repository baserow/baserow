use std::borrow::Cow;

use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;
use rust_xlsxwriter::{Workbook, XlsxError};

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

/// Writes one worksheet to the xlsx file at `path`.
///
/// `rows` is any iterable of rows, each an iterable of `str`. Rows are pulled
/// one at a time and streamed to a temporary file, so memory stays flat. An
/// exception raised while iterating propagates unchanged.
///
/// Every cell is written as text, so a value such as "=1+1" is never stored
/// as a formula. Values are prepared as `cell_text` describes.
#[pyfunction]
#[pyo3(signature = (path, rows, header=None, sheet_name="Sheet1"))]
fn write_sheet(
    py: Python<'_>,
    path: &str,
    rows: &Bound<'_, PyAny>,
    header: Option<Vec<String>>,
    sheet_name: &str,
) -> PyResult<()> {
    let mut workbook = Workbook::new();
    // Without ZIP64 a sheet over 4 GiB of XML can't be saved.
    workbook.use_zip_large_file(true);
    let worksheet = workbook
        .add_worksheet_with_constant_memory()
        .map_err(to_py_err)?;
    worksheet.set_name(sheet_name).map_err(to_py_err)?;

    let mut row_index: u32 = 0;
    if let Some(header) = header {
        for (col, value) in header.iter().enumerate() {
            worksheet
                .write_string(row_index, col as u16, clean_cell_text(value))
                .map_err(to_py_err)?;
        }
        row_index += 1;
    }

    for row in rows.try_iter()? {
        for (col, value) in row?.try_iter()?.enumerate() {
            let value = value?;
            let value: &str = value.extract()?;
            worksheet
                .write_string(row_index, col as u16, clean_cell_text(value))
                .map_err(to_py_err)?;
        }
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
