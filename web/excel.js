"use strict";

// 浏览器直接把管理员预览的数据写成一个工作表，不上传表格或调用第三方预览服务。
function scoreWorkbook({headers, dates, rows}) {
  const ns = "http://schemas.openxmlformats.org/spreadsheetml/2006/main";
  const rel = "http://schemas.openxmlformats.org/officeDocument/2006/relationships";
  const xml = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>';
  const escape = s => String(s).replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll(">", "&gt;");
  const col = n => n ? col(Math.floor((n - 1) / 26)) + String.fromCharCode(65 + (n - 1) % 26) : "";
  const text = (ref, value, style) => '<c r="' + ref + '" s="' + style + '" t="inlineStr"><is><t>' + escape(value) + '</t></is></c>';
  const number = (ref, value, style, formula = "") => '<c r="' + ref + '" s="' + style + '">' +
    (formula ? "<f>" + escape(formula) + "</f>" : "") + "<v>" + value + "</v></c>";
  const firstDay = headers.length + 1, total = headers.length + dates.length;
  const end = col(total);
  let data = '<row r="1" ht="26" customHeight="1">' +
    headers.map((label, i) => text(col(i + 1) + "1", label, 1)).join("") +
    dates.map((date, i) => number(col(i + firstDay) + "1", Date.parse(date) / 86400000 + 25569, 2)).join("") + "</row>";
  rows.forEach((student, i) => {
    const n = i + 2;
    const tint = student.state === "failed" ? 7 : student.state === "empty" ? 6 : 0;
    data += '<row r="' + n + '" ht="22" customHeight="1">' +
      text("A" + n, student.studentId, tint || 3) + text("B" + n, student.name, tint);
    if (tint) {
      // 未提交和登录失败的单元格只有底色，数值保持空白。
      for (let c = 3; c <= total; c++) data += '<c r="' + col(c) + n + '" s="' + (tint + 2) + '"/>';
    } else {
      const cells = col(firstDay) + n + ":" + end + n;
      const mean = 'IF(COUNT(' + cells + ')=0,"—",AVERAGE(' + cells + '))';
      data += number("C" + n, student.days, 0, "COUNTA(" + cells + ")") +
        (student.avg !== null ? number("D" + n, student.avg, 4, mean) :
          '<c r="D' + n + '" s="4" t="str"><f>' + escape(mean) + '</f><v>—</v></c>');
      student.data.forEach((value, j) => {
        const ref = col(j + firstDay) + n;
        if (value !== undefined) data += value === null ? text(ref, "待出分", 5) : number(ref, value, 0);
      });
    }
    data += "</row>";
  });
  const idWidth = Math.max(18, ...rows.map(r => r.studentId.length + 5));
  const nameWidth = Math.max(14, ...rows.map(r => Array.from(r.name).length * 2 + 5));
  // 数字格式、字体和底色。学号用文本格式 49，零分和未提交分别处理。
  const formats = [
    [0,0,0], [0,1,2], [164,1,2], [49,0,0], [2,0,0], [0,3,3],
    [49,2,4], [49,3,3], [0,2,4], [0,3,3],
  ];
  const styles = '<styleSheet xmlns="' + ns + '">' +
    '<numFmts count="1"><numFmt numFmtId="164" formatCode="yyyy-mm-dd"/></numFmts>' +
    '<fonts count="4"><font><sz val="10"/><name val="Microsoft YaHei"/></font>' +
    ["FFFFFFFF", "FFB52D2B", "FF754800"].map(color =>
      '<font><b/><sz val="10"/><color rgb="' + color + '"/><name val="Microsoft YaHei"/></font>').join("") + '</fonts>' +
    '<fills count="5"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill>' +
    ["FF116653", "FFFFF3C4", "FFFFF0EF"].map(color =>
      '<fill><patternFill patternType="solid"><fgColor rgb="' + color + '"/><bgColor indexed="64"/></patternFill></fill>').join("") + '</fills>' +
    '<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>' +
    '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>' +
    '<cellXfs count="' + formats.length + '">' + formats.map(([num,font,fill]) =>
      `<xf numFmtId="${num}" fontId="${font}" fillId="${fill}" borderId="0" xfId="0" applyNumberFormat="1" applyFont="1" applyFill="1" applyAlignment="1"><alignment horizontal="center" vertical="center"/></xf>`).join("") +
    '</cellXfs><cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles></styleSheet>';
  const relationships = items => '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">' +
    items.map(([type,target],i) => `<Relationship Id="rId${i+1}" Type="${rel}/${type}" Target="${target}"/>`).join("") + "</Relationships>";
  const files = {
    "[Content_Types].xml": '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">' +
      '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>' +
      '<Default Extension="xml" ContentType="application/xml"/>' +
      '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>' +
      '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>' +
      '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/></Types>',
    "_rels/.rels": relationships([["officeDocument","xl/workbook.xml"]]),
    "xl/workbook.xml": `<workbook xmlns="${ns}" xmlns:r="${rel}"><sheets><sheet name="全班每日成绩" sheetId="1" r:id="rId1"/></sheets><calcPr fullCalcOnLoad="1"/></workbook>`,
    "xl/_rels/workbook.xml.rels": relationships([["worksheet","worksheets/sheet1.xml"],["styles","styles.xml"]]),
    "xl/styles.xml": styles,
    "xl/worksheets/sheet1.xml": `<worksheet xmlns="${ns}"><sheetViews><sheetView workbookViewId="0"><pane xSplit="2" ySplit="1" topLeftCell="C2" activePane="bottomRight" state="frozen"/></sheetView></sheetViews><cols><col min="1" max="1" width="${idWidth}" customWidth="1"/><col min="2" max="2" width="${nameWidth}" customWidth="1"/><col min="3" max="${total}" width="16" customWidth="1"/></cols><sheetData>${data}</sheetData><autoFilter ref="A1:${end}${rows.length + 1}"/></worksheet>`,
  };
  return packWorkbook(files, xml);
}

function downloadScores(model) {
  const link = document.createElement("a");
  link.download = "湖南英语写作全班成绩-" + model.range + ".xlsx";
  link.href = URL.createObjectURL(scoreWorkbook(model));
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 5000);
}

// XLSX 是 ZIP 容器。仅打包上述固定路径，使用无压缩模式，兼容手机浏览器。
function packWorkbook(files, xml) {
  const encoder = new TextEncoder();
  const u16 = n => [n & 255, (n >>> 8) & 255];
  const u32 = n => [...u16(n), ...u16(n >>> 16)];
  const parts = [], directory = [];
  let offset = 0;
  for (const [path, content] of Object.entries(files)) {
    const name = encoder.encode(path), bytes = encoder.encode(xml + content);
    let crc = -1;
    for (const byte of bytes) {
      crc ^= byte;
      for (let i = 0; i < 8; i++) crc = (crc >>> 1) ^ (crc & 1 ? 0xedb88320 : 0);
    }
    const fields = [...u16(20), ...u16(0), ...u16(0), ...u16(0), ...u16(33),
      ...u32(~crc), ...u32(bytes.length), ...u32(bytes.length), ...u16(name.length), ...u16(0)];
    const header = new Uint8Array([...u32(0x04034b50), ...fields, ...name]);
    parts.push(header, bytes);
    directory.push(new Uint8Array([...u32(0x02014b50), ...u16(20), ...fields, ...u16(0),
      ...u16(0), ...u16(0), ...u32(0), ...u32(offset), ...name]));
    offset += header.length + bytes.length;
  }
  const size = directory.reduce((n, part) => n + part.length, 0);
  const end = new Uint8Array([...u32(0x06054b50), ...u32(0), ...u16(directory.length),
    ...u16(directory.length), ...u32(size), ...u32(offset), ...u16(0)]);
  return new Blob([...parts, ...directory, end], {type: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"});
}
