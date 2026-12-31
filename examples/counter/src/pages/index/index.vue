<template>
  <div class="stage" @click="add">
    <div class="bar">
      <text class="heading">DEV LAB</text>
      <div class="stripes">
        <text class="red">R</text>
        <text class="green">G</text>
        <text class="blue">B</text>
      </div>
      <text class="version">BUILD A10</text>
    </div>
    <div class="body">
      <text class="hint">Tap +1</text>
      <text class="num">{{ count }}</text>
    </div>
  </div>
</template>
<script>
export default {
  name: 'index',
  data() {
    return { count: 0 }
  },
  methods: {
    onShow() { console.log('VM_DEV_READY_A10') },
    add() {
      this.count = this.count + 1
      console.log('VM_DEV_TAP_A10_' + this.count)
    }
  }
}
</script>
<style scoped>
.stage { width: 640px; height: 260px; background-color: #104fba; flex-direction: column; }
.bar { width: 640px; height: 52px; flex-direction: row; justify-content: space-between; align-items: center; background-color: #142337; }
.heading { margin-left: 32px; color: #eff8ff; font-size: 26px; font-weight: bold; }
.stripes { width: 156px; height: 38px; flex-direction: row; }
.red { width: 52px; height: 38px; color: #ffffff; font-size: 24px; background-color: #f02020; text-align: center; }
.green { width: 52px; height: 38px; color: #ffffff; font-size: 24px; background-color: #00ae42; text-align: center; }
.blue { width: 52px; height: 38px; color: #ffffff; font-size: 24px; background-color: #2040f0; text-align: center; }
.version { margin-right: 32px; color: #ffffff; font-size: 24px; }
.body { width: 640px; height: 86px; flex-direction: row; justify-content: space-between; align-items: center; }
.hint { margin-left: 36px; color: #ffffff; font-size: 38px; }
.num { margin-right: 45px; color: #ffffff; font-size: 60px; }
</style>
