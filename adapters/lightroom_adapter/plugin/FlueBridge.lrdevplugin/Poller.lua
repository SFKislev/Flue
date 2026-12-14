-- Lightroom plugins cannot listen on a port, so this task calls out to the Flue daemon:
--   shell -> lightroom_bridge.py -> daemon <- (long-poll, here) Poller -> Ops -> Lightroom SDK
local LrHttp = import 'LrHttp'
local LrTasks = import 'LrTasks'
local LrApplication = import 'LrApplication'
local LrPathUtils = import 'LrPathUtils'
local LrPrefs = import 'LrPrefs'
local json = require 'Json'
local Ops = require 'Ops'
local Config = require 'Config'

local Poller = {}
local prefs = LrPrefs.prefsForPlugin()
local running = false
local st = { connected = false, paired = false, jobs = 0, lastError = nil }

local function base() return string.format('http://%s:%d', Config.host, Config.port) end

local function urlencode(s)
  return (tostring(s):gsub('[^%w%-%._~]', function(c) return string.format('%%%02X', c:byte()) end))
end

local function client_id()
  if not prefs.clientId then
    math.randomseed(os.time())
    prefs.clientId = string.format('lr-%08x%06x', os.time() % 0xFFFFFFFF, math.random(0, 0xFFFFFF))
  end
  return prefs.clientId
end

local function auth() return { { field = 'X-Bridge-Token', value = prefs.token } } end

local function get(path, headers, timeout)
  local body, hdrs = LrHttp.get(base() .. path, headers, timeout)
  return body, (hdrs and hdrs.status) or 0
end

local function post(path, tbl, headers)
  headers = headers or {}
  headers[#headers + 1] = { field = 'Content-Type', value = 'application/json' }
  local body, hdrs = LrHttp.post(base() .. path, json.encode(tbl), headers, 'POST', 60)
  return body, (hdrs and hdrs.status) or 0
end

local function catalog_name()
  local ok, name = pcall(function() return LrPathUtils.leafName(LrApplication.activeCatalog():getPath()) end)
  return ok and name or 'Lightroom'
end

-- Not paired yet: ask the daemon to list us as "waiting"; `lightroom_bridge.py pair` approves it.
local function pair_step()
  local cid = client_id()
  local _, status = post('/pair-request', { client = cid, file = catalog_name(), editor = 'lr' })
  if status ~= 200 then
    st.connected = false
    LrTasks.sleep(3)
    return
  end
  st.connected = true
  local body = get('/pair-status?client=' .. urlencode(cid), nil, 10)
  local ok, res = pcall(json.decode, body or '')
  if ok and type(res) == 'table' and res.state == 'approved' and res.token then
    prefs.token = res.token
    st.paired = true
  else
    LrTasks.sleep(1)
  end
end

local function info()
  local ok, s = pcall(function()
    local cat = LrApplication.activeCatalog()
    return { sel = #cat:getTargetPhotos(), module = import('LrApplicationView').getCurrentModuleName() }
  end)
  return ok and json.encode(s) or '{}'
end

function Poller.step()
  if not prefs.token then
    st.paired = false
    return pair_step()
  end
  st.paired = true
  local cid = client_id()
  local path = '/poll?client=' .. urlencode(cid) .. '&file=' .. urlencode(catalog_name()) .. '&editor=lr&info=' .. urlencode(info())
  local body, status = get(path, auth(), 30)
  if status == 204 then
    st.connected = true
    return
  elseif status == 200 then
    st.connected = true
    local ok, msg = pcall(json.decode, body)
    if not ok or type(msg) ~= 'table' then
      st.lastError = 'bad job payload'
      return
    end
    local res = Ops.run(msg.job)
    st.jobs = st.jobs + 1
    post('/result', { client = cid, jid = msg.jid, res = res }, auth())
  elseif status == 401 then
    prefs.token = nil -- daemon was reset; pair again
    st.paired = false
  else
    st.connected = false
    LrTasks.sleep(3) -- daemon not running: normal until the shell uses the bridge
  end
end

function Poller.start()
  if running then return end
  running = true
  LrTasks.startAsyncTask(function()
    while running do
      local ok, err = pcall(Poller.step)
      if not ok then
        st.lastError = tostring(err)
        LrTasks.sleep(3)
      end
    end
  end)
end

function Poller.stop() running = false end
function Poller.state() return st end

return Poller
