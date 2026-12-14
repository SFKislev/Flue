local LrTasks = import 'LrTasks'
local LrDialogs = import 'LrDialogs'
local Poller = require 'Poller'
local Config = require 'Config'

LrTasks.startAsyncTask(function()
  local s = Poller.state()
  local lines = {
    'Daemon: http://' .. Config.host .. ':' .. Config.port,
    'Paired: ' .. (s.paired and 'yes' or 'no - run `lightroom_bridge.py pair` in a shell'),
    'Connected: ' .. (s.connected and 'yes' or 'no (no daemon running yet is normal)'),
    'Jobs run: ' .. tostring(s.jobs),
  }
  if s.lastError then lines[#lines + 1] = 'Last error: ' .. s.lastError end
  LrDialogs.message('Flue Bridge', table.concat(lines, '\n'), 'info')
end)
