//! PaperWord workspace. WPF supplies the current selection and paints the view.
//! No document bytes, paths, OS handles or Rust-owned buffers cross this boundary.
use std::slice;

#[repr(C)]
#[derive(Default, Copy, Clone)]
pub struct Queue {
    total: u32,
    complete: u32,
    failed: u32,
    pdfs: u32,
    selection: u32, // 0 none, 1 pending, 2 ready, 3 failed
    running: u32,   // 0 idle, 1 converting, 2 stopping
}

#[repr(C)]
#[derive(Default)]
pub struct View {
    show_queue: i32,
    show_pdf: i32,
    show_images: i32,
    can_run: i32,
    can_edit: i32,
    can_remove: i32,
    show_results: i32,
    show_retry: i32,
    remaining_only: i32,
}

fn workspace(q: Queue) -> (View, String) {
    let any = q.total != 0;
    let idle = q.running == 0;
    let remaining = q.total.saturating_sub(q.complete);
    let label = match q.running {
        2 => "正在收尾".into(),
        1 => "本份完成后停止".into(),
        _ if remaining > 0 && q.failed == remaining => format!("重试失败 {} 份", remaining),
        _ if q.complete == 0 => "开始转换".into(),
        _ if remaining == 0 => "全部重新转换".into(),
        _ => format!("转换剩余 {} 份", remaining),
    };
    let view = View {
        show_queue: any as i32,
        show_pdf: (!any || q.pdfs > 0) as i32,
        show_images: (q.pdfs < q.total) as i32,
        can_run: (any && q.running != 2) as i32,
        can_edit: idle as i32,
        can_remove: (idle && q.selection != 0) as i32,
        show_results: (idle && q.selection == 2) as i32,
        show_retry: (idle && q.total > 1 && matches!(q.selection, 2 | 3)) as i32,
        remaining_only: (remaining != 0) as i32,
    };
    (view, label)
}

#[repr(C)]
#[derive(Default)]
pub struct Options {
    mode: u32,
    ocr: u32,
    formula: u32,
    photo: u32,
    correct_images: u32,
}

fn pages(input: &str) -> Option<String> {
    fn number(s: &str) -> Option<i32> {
        let s = s.trim();
        if !s.bytes().all(|b| b.is_ascii_digit()) { return None; }
        s.parse::<i32>().ok().filter(|&n| n > 0)
    }
    if input.trim().is_empty() { return Some(String::new()); }
    let mut ranges = Vec::new();
    for field in input.split([',', '，']) {
        if let Some((a, b)) = field.split_once('-') {
            let (a, b) = (number(a)?, number(b)?);
            if a > b { return None; }
            ranges.push(format!("{a}-{b}"));
        } else {
            ranges.push(number(field)?.to_string());
        }
    }
    Some(ranges.join(","))
}

// Only validated page numbers and fixed option strings reach the worker.
fn plan(opts: Options, range: &str) -> Option<String> {
    let mode = ["local", "independent", "efficient", "calibrate", "auto", "cross"].get(opts.mode as usize)?;
    let ocr = ["auto", "off", "always", "draft", "smart"].get(opts.ocr as usize)?;
    let formula = ["", " --editable-math", " --formula-images"].get(opts.formula as usize)?;
    let range = pages(range)?;
    let mut args = format!("--mode {mode} --ocr {ocr}{formula}");
    if !range.is_empty() { args.push_str(" --pages "); args.push_str(&range); }
    if opts.photo != 0 && *ocr != "off" { args.push_str(" --photo"); }
    if opts.correct_images == 0 { args.push_str(" --plain-images"); }
    Some(args)
}

// Both exports write UTF-16 into the caller's fixed, uniquely borrowed buffer.
// A negative length signals a validation failure or an undersized buffer.
fn write_text(s: &str, buf: &mut [u16]) -> i32 {
    let len = s.encode_utf16().count();
    if len > buf.len() { return -1; }
    for (ch, out) in s.encode_utf16().zip(buf) { *out = ch; }
    len as i32
}

#[no_mangle]
pub extern "C" fn pw_view(q: Queue, view: &mut View, label: &mut [u16; 64]) -> i32 {
    let (next, text) = workspace(q);
    *view = next;
    write_text(&text, label)
}

/// # Safety
/// range points to at least len UTF-16 units for this call. The binding passes a
/// pinned string and a separate 640-unit mutable output array.
#[no_mangle]
pub unsafe extern "C" fn pw_plan(opts: Options, range: *const u16, len: u32, out: &mut [u16; 640]) -> i32 {
    if range.is_null() || len > 500 { return -1; }
    let units = unsafe { slice::from_raw_parts(range, len as usize) };
    match String::from_utf16(units).ok().and_then(|s| plan(opts, &s)) {
        Some(text) => write_text(&text, out),
        None => -1,
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn empty_and_mixed() {
        let empty = workspace(Queue::default()).0;
        assert_eq!((empty.show_queue, empty.can_run, empty.show_pdf), (0, 0, 1));
        let mixed = workspace(Queue { total: 2, pdfs: 1, ..Queue::default() }).0;
        assert_eq!((mixed.show_images, mixed.show_pdf, mixed.can_run), (1, 1, 1));
        assert_eq!(workspace(Queue { total: 2, ..Queue::default() }).0.show_pdf, 0);
    }
    #[test]
    fn appended_and_failed_documents() {
        let mut q = Queue { total: 3, complete: 2, selection: 2, ..Queue::default() };
        let (v, label) = workspace(q);
        assert_eq!(label, "转换剩余 1 份");
        assert_eq!((v.show_results, v.remaining_only, v.show_retry), (1, 1, 1));
        q.failed = 1;
        q.selection = 3;
        assert_eq!(workspace(q).1, "重试失败 1 份");
        assert_eq!(workspace(q).0.show_results, 0);
        q.complete = 3;
        q.failed = 0;
        assert_eq!(workspace(q).0.remaining_only, 0);
    }
    #[test]
    fn stopping_locks_edits() {
        let mut q = Queue { total: 2, selection: 2, running: 1, ..Queue::default() };
        assert_eq!(workspace(q).1, "本份完成后停止");
        q.running = 2;
        let v = workspace(q).0;
        assert_eq!((v.can_run, v.can_edit, v.can_remove, v.show_retry), (0, 0, 0, 0));
    }
    #[test]
    fn valid_plans() {
        assert_eq!(plan(Options { mode: 5, correct_images: 1, ..Options::default() }, "").unwrap(), "--mode cross --ocr auto");
        let opts = Options { mode: 3, ocr: 4, formula: 1, photo: 1, correct_images: 1 };
        assert_eq!(plan(opts, " 1， 3 - 05 ").unwrap(), "--mode calibrate --ocr smart --editable-math --pages 1,3-5 --photo");
        let opts = Options { mode: 4, ocr: 1, formula: 2, photo: 1, correct_images: 0 };
        assert_eq!(plan(opts, "").unwrap(), "--mode auto --ocr off --formula-images --plain-images");
    }
    #[test]
    fn reject_bad_options() {
        for bad in ["1 2", "3-2", "5,,7", "0", "1-2-3", "1 --mode auto", "1,", "-1", "2147483648"] {
            assert!(pages(bad).is_none(), "{bad}");
        }
        assert!(plan(Options { mode: 10, ..Options::default() }, "").is_none());
    }
}
