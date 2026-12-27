// Starts NOLF 2 with the Chinese package at desktop resolution (the client DLL makes it borderless).
//
// The original game files are never changed.  Everything the package needs lives in the NOLF2_CN
// folder, including a copy of Lithtech.exe that gets the changes the Modernizer needs, the UTF-8
// code page manifest and the large address aware flag on the first start.  Extra arguments are
// passed on to the game.
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <wincrypt.h>
#include <string>
#include <vector>

#pragma comment(lib, "advapi32.lib")
#pragma comment(lib, "user32.lib")

static const wchar_t kTitle[] = L"《无人永生2》中文版";

static int Fail(const std::wstring& text) {
    MessageBoxW(nullptr, text.c_str(), kTitle, MB_ICONERROR | MB_SETFOREGROUND);
    return 1;
}

static bool Exists(const std::wstring& path) {
    return GetFileAttributesW(path.c_str()) != INVALID_FILE_ATTRIBUTES;
}

static bool ReadAll(const std::wstring& path, std::vector<BYTE>& data) {
    HANDLE file = CreateFileW(path.c_str(), GENERIC_READ, FILE_SHARE_READ, nullptr, OPEN_EXISTING, 0, nullptr);
    if (file == INVALID_HANDLE_VALUE) return false;
    data.resize(GetFileSize(file, nullptr));
    DWORD read = 0;
    bool ok = ReadFile(file, data.data(), (DWORD)data.size(), &read, nullptr) && read == data.size();
    CloseHandle(file);
    return ok;
}

static bool WriteAll(const std::wstring& path, const std::vector<BYTE>& data) {
    HANDLE file = CreateFileW(path.c_str(), GENERIC_WRITE, 0, nullptr, CREATE_ALWAYS, 0, nullptr);
    if (file == INVALID_HANDLE_VALUE) return false;
    DWORD written = 0;
    bool ok = WriteFile(file, data.data(), (DWORD)data.size(), &written, nullptr) && written == data.size();
    CloseHandle(file);
    return ok;
}

// The places where the Modernizer changes the engine
struct Change { DWORD offset; BYTE before, after; };
static const Change kChanges[] = {{0x0ED0D, 0x84, 0xA8}, {0x0ED0E, 0xC0, 0x00}, {0xC1E58, 0x75, 0xEB},
                                  {0xC1E59, 0x09, 0x13}, {0xC1E61, 0x74, 0xEB}};

// MD5 of the unmodified Lithtech.exe 1.3.  The changes are made at fixed places in this version.
static bool IsSupportedEngine(const std::vector<BYTE>& data) {
    static const BYTE kExpected[16] = {0xa2, 0xfd, 0xc5, 0x59, 0xb0, 0xd0, 0xfe, 0x55,
                                       0xe0, 0xfc, 0x55, 0x03, 0x92, 0x73, 0x06, 0xcb};
    HCRYPTPROV provider = 0;
    HCRYPTHASH hash = 0;
    BYTE digest[16] = {};
    DWORD size = sizeof(digest);
    if (!CryptAcquireContextW(&provider, nullptr, nullptr, PROV_RSA_FULL, CRYPT_VERIFYCONTEXT)) return false;
    bool ok = CryptCreateHash(provider, CALG_MD5, 0, 0, &hash) &&
              CryptHashData(hash, data.data(), (DWORD)data.size(), 0) &&
              CryptGetHashParam(hash, HP_HASHVAL, digest, &size, 0) &&
              memcmp(digest, kExpected, sizeof(digest)) == 0;
    if (hash) CryptDestroyHash(hash);
    CryptReleaseContext(provider, 0);
    return ok;
}

static bool PrepareEngine(const std::wstring& source, const std::wstring& target, std::wstring& error) {
    std::vector<BYTE> data;
    if (!ReadAll(source, data)) {
        error = L"找不到 Lithtech.exe。请把汉化文件放在游戏根目录。";
        return false;
    }
    DWORD pe = data.size() > 0x40 ? *(DWORD*)&data[0x3C] : 0;
    if (!pe || pe + 24 > data.size()) {
        error = L"Lithtech.exe 已损坏。";
        return false;
    }
    // Accept a file that already has the same changes, from the Modernizer or a large address patch
    WORD& flags = *(WORD*)&data[pe + 22];
    flags &= ~IMAGE_FILE_LARGE_ADDRESS_AWARE;
    for (const Change& change : kChanges) {
        if (change.offset < data.size() && data[change.offset] == change.after) data[change.offset] = change.before;
    }
    if (!IsSupportedEngine(data)) {
        error = L"不支持这个版本的 Lithtech.exe。\n需要已升级到 1.3 的游戏。";
        return false;
    }
    flags |= IMAGE_FILE_LARGE_ADDRESS_AWARE;
    for (const Change& change : kChanges) data[change.offset] = change.after;

    HRSRC resource = FindResourceW(nullptr, L"ENGINE_MANIFEST", RT_RCDATA);
    void* manifest = LockResource(LoadResource(nullptr, resource));
    const DWORD size = SizeofResource(nullptr, resource);
    const std::wstring temp = target + L".tmp";
    HANDLE update = nullptr;
    if (!WriteAll(temp, data) || !(update = BeginUpdateResourceW(temp.c_str(), FALSE)) ||
        !UpdateResourceW(update, RT_MANIFEST, MAKEINTRESOURCEW(1), 1033, manifest, size) ||
        !EndUpdateResourceW(update, FALSE) ||
        !MoveFileExW(temp.c_str(), target.c_str(), MOVEFILE_REPLACE_EXISTING)) {
        DeleteFileW(temp.c_str());
        error = L"无法写入 " + target + L"。\n请检查文件夹权限，或把游戏移出 Program Files。";
        return false;
    }
    return true;
}

int WINAPI wWinMain(HINSTANCE, HINSTANCE, PWSTR arguments, int) {
    SetProcessDPIAware();

    wchar_t self[MAX_PATH] = {};
    GetModuleFileNameW(nullptr, self, MAX_PATH);
    const std::wstring path(self);
    const std::wstring root = path.substr(0, path.find_last_of(L'\\') + 1);

    // Later files win over earlier ones
    static const wchar_t* const kGame[] = {L"GAME.REZ", L"SOUND.REZ", L"GAME2.REZ", L"GAMEDLL.REZ"};
    static const wchar_t* const kMore[] = {L"GAMEL.REZ", L"Custom", L"GAMEP.REZ", L"GAMEP2.REZ", L"MapPack001.rez", L"MapPack002.rez"};
    static const wchar_t* const kUpdate = L"Update_v1x3.rez";
    static const wchar_t* const kPack[] = {L"Upscale.PART1.REZ", L"Upscale.PART2.REZ", L"Upscale.PART3.REZ"};
    static const wchar_t* const kPackFolders[] = {L"Custom\\Mods\\Modernizer\\", L"Custom\\"};
    static const wchar_t* const kChinese = L"NOLF2_CN\\NOLF2_CN.REZ";
    static const wchar_t* const kChinesePack = L"NOLF2_CN_HD.REZ";

    std::wstring rez;
    auto add = [&](const std::wstring& name) { rez += L" -rez " + name; };
    for (const wchar_t* name : kGame) {
        if (!Exists(root + name)) return Fail(std::wstring(L"缺少游戏文件 ") + name + L"。\n请把汉化文件放在游戏的根目录。");
        add(name);
    }
    for (const wchar_t* name : kMore) {
        if (Exists(root + name)) add(name);
    }
    if (!Exists(root + kUpdate)) return Fail(std::wstring(L"缺少游戏文件 ") + kUpdate + L"。\n需要已升级到 1.3 的游戏。");
    add(kUpdate);

    // The texture pack is only used when it is complete
    bool hd = false;
    for (const wchar_t* folder : kPackFolders) {
        hd = true;
        for (const wchar_t* name : kPack) hd = hd && Exists(root + folder + name);
        if (!hd) continue;
        for (const wchar_t* name : kPack) add(std::wstring(folder) + name);
        break;
    }
    if (!Exists(root + kChinese)) return Fail(std::wstring(L"缺少汉化文件 ") + kChinese + L"，请重新安装。");
    add(kChinese);
    // The Chinese images for the texture pack are an optional download that goes next to the pack
    for (const wchar_t* folder : kPackFolders) {
        if (!hd || !Exists(root + folder + kChinesePack)) continue;
        add(std::wstring(folder) + kChinesePack);
        break;
    }

    const std::wstring engine = root + L"NOLF2_CN\\Lithtech.exe";
    std::wstring error;
    if (!Exists(engine) && !PrepareEngine(root + L"Lithtech.exe", engine, error)) return Fail(error);

    const int width = GetSystemMetrics(SM_CXSCREEN), height = GetSystemMetrics(SM_CYSCREEN);
    std::wstring command = L"\"" + engine + L"\" -windowtitle \"No One Lives Forever 2\"" + rez +
        L" +mod Modernizer +multiplayer 0 +DisableMusic 0 +DisableSound 0 +DisableTripBuf 0 +DisableHardwareCursor 0"
        L" +DisableHardwareSound 0 +DisableSoundFilters 0 +Windowed 1 +BitDepth 32"
        L" +ScreenWidth " + std::to_wstring(width) + L" +ScreenHeight " + std::to_wstring(height) + L" " + arguments;

    STARTUPINFOW startup = {sizeof(startup)};
    PROCESS_INFORMATION process = {};
    if (!CreateProcessW(engine.c_str(), &command[0], nullptr, nullptr, FALSE, 0, nullptr, root.c_str(), &startup, &process)) {
        return Fail(L"无法启动游戏，错误代码 " + std::to_wstring(GetLastError()) + L"。");
    }
    AllowSetForegroundWindow(process.dwProcessId);
    return 0;
}
