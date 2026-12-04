import { Controller } from "@hotwired/stimulus"

// The settings panel of QueryAtlas's own page: live slider values, presets, a tail quota that
// is what head and torso leave, quotas only for stratified sampling, and a hint once a
// setting differs from the results shown. The form still submits as a plain GET.
export default class extends Controller {
  static targets = ["cutHead", "cutTorso", "size", "allocHead", "allocTorso", "allocTail", "allocation", "dirty", "value"]
  static values = { trafficShares: Object, queryShares: Object }

  connect() {
    this.initial = new FormData(this.element)
    this.sync()
  }

  // A setting changed: keep the values consistent, show them, flag pending changes.
  sync() {
    const head = +this.cutHeadTarget.value
    if (+this.cutTorsoTarget.value <= head) this.cutTorsoTarget.value = Math.min(99, head + 1)
    const allocHead = +this.allocHeadTarget.value
    if (allocHead + +this.allocTorsoTarget.value > 100) this.allocTorsoTarget.value = 100 - allocHead
    this.allocTailTarget.value = 100 - allocHead - +this.allocTorsoTarget.value

    this.valueTargets.forEach(el => {
      const input = this.element.elements[el.dataset.for]
      el.textContent = el.dataset.for === "size" ? (+input.value).toLocaleString() : `${input.value}%`
    })
    const method = this.element.querySelector("input[name=method]:checked")?.value
    this.allocationTarget.hidden = method !== "stratified"
    this.dirtyTarget.hidden = !this.changed()
  }

  cuts({ params: { head, torso } }) {
    this.cutHeadTarget.value = head
    this.cutTorsoTarget.value = torso
    this.sync()
  }

  equal() { this.allocate({ head: 33, torso: 33 }) }
  likeTraffic() { this.allocate(this.trafficSharesValue) }
  likeQueries() { this.allocate(this.querySharesValue) }

  allocate({ head, torso }) {
    this.allocHeadTarget.value = Math.round(head)
    this.allocTorsoTarget.value = Math.round(torso)
    this.sync()
  }

  changed() {
    const now = new FormData(this.element)
    const keys = new Set([...now.keys(), ...this.initial.keys()])
    return [...keys].some(k => now.getAll(k).join() !== this.initial.getAll(k).join())
  }
}
