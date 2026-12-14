-- A small fake of the Lightroom Classic SDK, enough to drive the real plugin code (Lua 5.1 via lupa).
-- host: { http = fn(method, url, body, token) -> body, status ; sleep = fn(s) ; b64 = fn(s) }
return function(host)
  local M = { undo = {}, fs = {}, exports = {}, added = {} }

  -- ----------------------------------------------------------------- photos
  local Photo = {}
  Photo.__index = Photo
  function Photo:getRawMetadata(k)
    if k == 'uuid' then return self.uuid end
    if k == 'dimensions' then return { width = 6000, height = 4000 } end
    if k == 'colorNameForLabel' then return self.raw.label or 'none' end
    if k == 'fileFormat' then return 'RAW' end
    if k == 'path' then return '/photos/' .. self.name end
    return self.raw[k]
  end
  function Photo:getFormattedMetadata(k)
    if k == 'fileName' then return self.name end
    if k == 'keywordTags' then return table.concat(self.keywords, ', ') end
    return self.raw['fmt_' .. k]
  end
  function Photo:setRawMetadata(k, v) self.raw[k] = v end
  function Photo:getDevelopSettings()
    local t = {}
    for k, v in pairs(self.dev) do t[k] = v end
    return t
  end
  function Photo:applyDevelopSettings(s) for k, v in pairs(s) do self.dev[k] = v end end
  function Photo:applyDevelopPreset(preset, plugin)
    assert(plugin ~= nil, 'plugin argument required')
    for k, v in pairs(preset.settings) do self.dev[k] = v end
  end
  function Photo:addKeyword(kw) self.keywords[#self.keywords + 1] = kw.name end
  function Photo:removeKeyword(kw)
    for i, n in ipairs(self.keywords) do if n == kw.name then table.remove(self.keywords, i) break end end
  end
  function Photo:requestJpegThumbnail(w, h, cb)
    M.last_thumb = { w = w, h = h }
    cb('JPEGBYTES:' .. tostring(self.dev.Exposure2012 or 0), nil)
    return {}
  end

  local function newphoto(spec)
    return setmetatable({
      uuid = spec.uuid, name = spec.name, keywords = spec.keywords or {},
      raw = { rating = spec.rating or 0, pickStatus = spec.pick or 0, label = spec.label },
      dev = spec.dev or {},
    }, Photo)
  end

  M.photos = {}
  M.selection = {}
  function M.add_photo(spec)
    local p = newphoto(spec)
    M.photos[#M.photos + 1] = p
    return p
  end

  -- ----------------------------------------------------------------- catalog
  local collections = {}
  local Collection = {}
  Collection.__index = Collection
  function Collection:getName() return self.name end
  function Collection:getPhotos() return self.photos end
  function Collection:addPhotos(list) for _, p in ipairs(list) do self.photos[#self.photos + 1] = p end end
  function Collection:getChildCollections() return {} end
  function Collection:getChildCollectionSets() return {} end

  local keywords = {}
  local catalog = {}
  function catalog:getPath() return '/lr/Test Catalog.lrcat' end
  function catalog:getTargetPhotos() return M.selection end
  function catalog:getTargetPhoto() return M.selection[1] end
  function catalog:getAllPhotos() return M.photos end
  function catalog:getMultipleSelectedOrAllPhotos() return #M.selection > 0 and M.selection or M.photos end
  function catalog:getActiveSources() return { { getName = function() return 'All Photographs' end } } end
  function catalog:findPhotoByUuid(u)
    for _, p in ipairs(M.photos) do if p.uuid == u then return p end end
  end
  function catalog:findPhotoByPath(path)
    for _, p in ipairs(M.photos) do if '/photos/' .. p.name == path then return p end end
  end
  function catalog:withWriteAccessDo(name, fn, opts)
    M.undo[#M.undo + 1] = name
    fn({})
    return 'executed'
  end
  function catalog:batchGetRawMetadata(photos, keys)
    local out = {}
    for _, p in ipairs(photos) do
      local m = {}
      for _, k in ipairs(keys) do m[k] = p:getRawMetadata(k) end
      out[p] = m
    end
    return out
  end
  function catalog:createKeyword(name)
    keywords[name] = keywords[name] or { name = name }
    return keywords[name]
  end
  function catalog:createCollection(name)
    collections[name] = collections[name] or setmetatable({ name = name, photos = {} }, Collection)
    return collections[name]
  end
  function catalog:getChildCollections()
    local out = {}
    for _, c in pairs(collections) do out[#out + 1] = c end
    return out
  end
  function catalog:getChildCollectionSets() return {} end
  function catalog:addPhoto(path)
    local p = newphoto({ uuid = 'ADDED-' .. (#M.added + 1), name = path:match('[^/]+$') })
    M.photos[#M.photos + 1] = p
    M.added[#M.added + 1] = path
    return p
  end
  M.collections = collections

  -- ----------------------------------------------------------------- modules
  local presets = { { name = 'Warm Film', settings = { Temperature = 6000, GrainAmount = 20 } }, { name = 'B&W High Contrast', settings = { Contrast2012 = 60 } } }
  M.modules = {
    LrApplication = {
      activeCatalog = function() return catalog end,
      versionTable = function() return { major = 14, minor = 1 } end,
      developPresetFolders = function()
        return { { getName = function() return 'User Presets' end,
                   getDevelopPresets = function()
                     local out = {}
                     for _, pr in ipairs(presets) do out[#out + 1] = { getName = function() return pr.name end, settings = pr.settings } end
                     return out
                   end } }
      end,
    },
    LrApplicationView = { getCurrentModuleName = function() return 'develop' end },
    LrTasks = { startAsyncTask = function(fn) M.task = fn end, sleep = function(s) host.sleep(s) end },
    LrHttp = {
      get = function(url, headers, timeout)
        local token
        for _, h in ipairs(headers or {}) do if h.field == 'X-Bridge-Token' then token = h.value end end
        local body, status = host.http('GET', url, nil, token)
        return body, { status = status }
      end,
      post = function(url, body, headers, method, timeout)
        local token
        for _, h in ipairs(headers or {}) do if h.field == 'X-Bridge-Token' then token = h.value end end
        local rbody, status = host.http('POST', url, body, token)
        return rbody, { status = status }
      end,
    },
    LrPathUtils = { leafName = function(p) return p:match('[^/\\]+$') end },
    LrStringUtils = { encodeBase64 = function(s) return host.b64(s) end },
    LrPrefs = { prefsForPlugin = function() M.prefs = M.prefs or {} return M.prefs end },
    LrFileUtils = {
      createAllDirectories = function(d) end,
      exists = function(p) return true end,
      files = function(dir)
        local list = {}
        for path in pairs(M.fs) do if path:sub(1, #dir + 1) == dir .. '/' then list[#list + 1] = path end end
        table.sort(list)
        local i = 0
        return function() i = i + 1 return list[i] end
      end,
    },
    LrExportSession = function(args)
      return {
        doExportOnCurrentTask = function()
          M.exports[#M.exports + 1] = args.exportSettings
          local s = args.exportSettings
          local ext = ({ JPEG = 'jpg', TIFF = 'tif', PNG = 'png', DNG = 'dng' })[s.LR_format]
          for _, p in ipairs(args.photosToExport) do
            M.fs[s.LR_export_destinationPathPrefix .. '/' .. p.name:gsub('%.%w+$', '') .. '.' .. ext] = true
          end
        end,
      }
    end,
  }

  return M
end
