<!doctype html><html lang="zh-CN"><meta charset=utf-8><meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
<meta http-equiv=refresh content=30><title>Project Sync · 同步状态</title>
<style>body{max-width:840px;margin:7vh auto;padding:20px;background:#f3f6f6;color:#193439;font:16px/1.6 system-ui}h1{color:#006f60}section{background:white;border-radius:16px;padding:20px}p{overflow-wrap:anywhere}table{border-collapse:collapse;width:100%;table-layout:fixed}td,th{text-align:left;border-bottom:1px solid #dbe4e3;padding:10px;overflow-wrap:anywhere}small{color:#486265}</style>
<small>Project Sync · @@TIME</small><h1>@@STATE</h1><section><b>已核验 @@COUNT　待传 @@PENDING　待复查 @@HELD　冲突 @@CONFLICT</b>
<p>@@MSG</p><small>已检查 @@ROOTS / @@TOTAL 个目录。下表最多列出 75 项。</small>
<table><thead><tr><th>相对路径</th><th>状态</th></tr></thead><tbody>@@TABLE</tbody></table></section>
<p>本机删除不传播。发现冲突时保留两份，请核对 NAS 的 private/inbox/sync-conflicts 目录。</p></html>
