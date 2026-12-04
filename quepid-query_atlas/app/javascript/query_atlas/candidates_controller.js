import { Controller } from "@hotwired/stimulus"

// The candidates table: a tab per stratum, and column sorting. Rows arrive sorted by frequency,
// high to low. A header click sorts ascending
// (numbers high to low first), then the other way, then back to the seeded order.
export default class extends Controller {
  static targets = ["tab", "body"]

  connect() {
    this.rows = [...this.bodyTarget.rows].sort((a, b) => a.dataset.seed - b.dataset.seed)
    const frequency = this.element.querySelector("th[data-numeric=desc]")
    this.sort = { index: frequency.cellIndex, dir: -1 }
  }

  filter({ params: { stratum } }) {
    this.tabTargets.forEach(tab => tab.classList.toggle("active", tab.dataset.queryAtlasCandidatesStratumParam === stratum))
    this.rows.forEach(row => { row.hidden = stratum !== "all" && row.dataset.stratum !== stratum })
  }

  order({ currentTarget }) {
    const index = currentTarget.cellIndex
    const first = currentTarget.dataset.numeric === "desc" ? -1 : 1
    if (this.sort.index !== index) this.sort = { index, dir: first }
    else if (this.sort.dir === first) this.sort.dir = -first
    else this.sort = { index: null, dir: 1 }

    const value = row => row.cells[this.sort.index].dataset.sort
    const compare = (a, b) => (isNaN(a) || isNaN(b) ? a.localeCompare(b) : a - b)
    const rows = this.sort.index === null ? this.rows : [...this.rows].sort((a, b) => this.sort.dir * compare(value(a), value(b)))
    this.bodyTarget.append(...rows)
    this.element.querySelectorAll("th[data-action]").forEach(th => {
      th.querySelector("span").textContent = th.cellIndex === this.sort.index ? (this.sort.dir > 0 ? " ▲" : " ▼") : ""
    })
  }
}
