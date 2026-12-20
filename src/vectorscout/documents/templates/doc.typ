// VectorScout document template (Phase 9, PLAN.md §3.11).
//
// Every piece of text comes from doc.json as a string, so nothing in a source or a note can be read as
// Typst markup. Text arrives as runs: {"t": "plain text"} or {"c": 3}, a citation of bibliography entry 3.

#let data = json("doc.json")
#let accent = rgb("#1f4e8c")
#let muted = luma(105)

#set document(title: data.title)
#set page(
  paper: "a4",
  margin: (x: 2.2cm, top: 2.4cm, bottom: 2.2cm),
  numbering: "1",
  header: context {
    if counter(page).get().first() > 1 {
      set text(size: 8pt, fill: muted)
      data.title
      h(1fr)
      "VectorScout"
    }
  },
)
#set text(font: "Libertinus Serif", size: 10.5pt, lang: "en")
#set par(justify: true, leading: 0.62em)
#show link: set text(fill: accent)
#show heading: set block(above: 1.3em, below: 0.7em)
#show heading.where(level: 1): it => {
  if data.breaks { pagebreak(weak: true) }
  block(above: 1.6em, below: 0.9em, text(size: 17pt, weight: "bold", it.body))
}
#show heading.where(level: 2): set text(size: 13pt)
#show heading.where(level: 3): set text(size: 11.5pt)
#show heading.where(level: 4): set text(size: 10.5pt, style: "italic")

// -- text runs ------------------------------------------------------------------------------------

#let runs(rs) = {
  for r in rs {
    if "c" in r {
      link(label("src-" + str(r.c)), text(size: 0.85em, "[" + str(r.c) + "]"))
    } else {
      r.t
    }
  }
}

#let has(rs) = rs != none and rs.len() > 0

// -- blocks ---------------------------------------------------------------------------------------

#let item(it, depth, style) = {
  let content = {
    text(weight: "bold", runs(it.label))
    if has(it.body) {
      linebreak()
      runs(it.body)
    }
    for f in it.fields {
      linebreak()
      text(style: "italic", fill: muted, f.name + ": ")
      runs(f.value)
    }
  }
  let inner = grid(columns: (auto, 1fr), column-gutter: 0.45em,
    text(weight: "bold", fill: accent, "[" + it.address + "]"), content)
  if style == "cards" {
    block(width: 100%, inset: 8pt, radius: 4pt, stroke: 0.6pt + luma(200), above: 0.6em, inner)
  } else {
    block(inset: (left: depth * 1.2em), above: 0.55em, inner)
  }
  for c in it.children { item(c, depth + 1, style) }
}

#let render-block(b) = {
  if b.type == "heading" {
    heading(level: calc.min(b.level + 2, 4), outlined: false, runs(b.runs))
  } else if b.type == "paragraph" {
    par(runs(b.runs))
  } else if b.type == "note" {
    let colour = if b.tone == "warning" { rgb("#b45309") } else { luma(160) }
    block(stroke: (left: 2pt + colour), inset: (left: 8pt, y: 3pt), above: 0.8em, emph(runs(b.runs)))
  } else if b.type == "items" {
    if b.title != none { heading(level: 4, outlined: false, b.title) }
    for it in b.items { item(it, 0, b.style) }
  } else if b.type == "steps" {
    if b.title != none { heading(level: 4, outlined: false, b.title) }
    enum(..b.steps.map(s => runs(s)))
  } else if b.type == "table" {
    if b.title != none { heading(level: 4, outlined: false, b.title) }
    table(
      columns: b.columns.len(),
      inset: 5pt,
      stroke: 0.5pt + luma(190),
      table.header(..b.columns.map(c => text(weight: "bold", c))),
      ..b.rows.map(row => row.map(c => runs(c))).flatten(),
    )
  }
}

#let render-figure(f) = {
  figure(
    image(f.file, width: f.width * 1%),
    caption: {
      runs(f.caption)
      if f.link != none {
        " "
        link(f.link, f.link)
      }
    },
  )
}

// -- layouts per output type ----------------------------------------------------------------------

#let output-body(p) = {
  for f in p.figures.filter(f => f.place == "top") { render-figure(f) }
  for b in p.blocks { render-block(b) }
  for f in p.figures.filter(f => f.place != "top") { render-figure(f) }
}

#let layouts = (
  // a lesson of a `teach` course: framed, so each lesson reads as one unit
  lesson: p => block(width: 100%, inset: 10pt, radius: 4pt, fill: luma(248), stroke: 0.5pt + luma(215),
    output-body(p)),
  // `foundation`, `core`, `jargon`: the concept map first, then the numbered concepts
  map: p => output-body(p),
  // `scan`, `focus`: story cards
  cards: p => output-body(p),
  default: p => output-body(p),
)

#let render-part(p) = {
  if p.type == "note" {
    block(width: 100%, inset: 8pt, radius: 3pt, fill: rgb("#fff8e6"), above: 0.9em, {
      text(size: 8.5pt, fill: muted, if p.meta != none { "Your note · " + p.meta } else { "Your note" })
      linebreak()
      p.text
    })
  } else {
    if p.heading != none { heading(level: 2, p.heading) }
    if p.meta != none { text(size: 8.5pt, fill: muted, p.meta) }
    let layout = layouts.at(p.layout, default: layouts.default)
    layout(p)
  }
}

// -- the document ---------------------------------------------------------------------------------

#block(below: 1.4em, {
  text(size: 24pt, weight: "bold", data.title)
  linebreak()
  text(size: 10pt, fill: muted, data.subtitle)
})

#if data.contents {
  // Not a heading: the contents stay on the first page, under the title.
  block(above: 1em, below: 0.6em, text(size: 13pt, weight: "bold", "Contents"))
  outline(title: none, depth: 2)
}

#if data.map != none {
  render-figure(data.map)
}

#for s in data.sections {
  heading(level: 1, s.title)
  if s.label != none { text(size: 8.5pt, fill: muted, "Path: " + s.label) }
  for f in s.figures { render-figure(f) }
  for p in s.parts { render-part(p) }
}

#if data.bibliography.len() > 0 {
  heading(level: 1, "Sources")
  set par(justify: false)
  for e in data.bibliography [
    #block(above: 0.6em, {
      text(weight: "bold", "[" + str(e.n) + "] ")
      e.title
      if e.detail != "" { ". " + e.detail }
      ". "
      link(e.url, e.url)
    }) #label("src-" + str(e.n))
  ]
}

#context [#metadata(counter(page).final().first()) <page-count>]
