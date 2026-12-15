<script setup>
import PageHeader from '../components/PageHeader.vue'
import EmptyState from '../components/EmptyState.vue'
</script>

<template>
  <div><PageHeader eyebrow="ACCESS CONTROL" title="无权访问此工作区" description="当前角色没有该页面权限；资源级授权仍由服务端独立校验。" /><section class="panel"><EmptyState icon="lock" title="角色路由守卫已阻止访问" description="请返回总览，或联系管理员调整账号角色。"><RouterLink class="button button-primary" :to="{ name: 'dashboard' }">返回总览</RouterLink></EmptyState></section></div>
</template>