// SPDX-License-Identifier: GPL-2.0-or-later
// Host-only exercise of the production graphics restore gate. The caller
// supplies synthetic descriptor/command fixtures and a separately built bank.
#include "../packaging/ios/LiveShader.cpp"
#include <array>
#include <fcntl.h>
#include <fstream>
#include <iostream>
#include <sys/stat.h>

static std::vector<uint8_t> file(const char *path) {
    std::ifstream in(path, std::ios::binary | std::ios::ate);
    auto size = in.tellg();
    if (size < 0) throw std::runtime_error("cannot read input");
    std::vector<uint8_t> out(size);
    in.seekg(0);
    in.read(reinterpret_cast<char *>(out.data()), size);
    if (!in.good()) throw std::runtime_error("short input");
    return out;
}
static uint32_t u32(const std::vector<uint8_t> &data, size_t at) {
    if (at + 4 > data.size()) throw std::runtime_error("short word");
    uint32_t value;
    std::memcpy(&value, data.data() + at, 4);
    return value;
}
struct TestMemory {
    std::array<uint8_t, 4096> fetch{};
    std::array<uint32_t, 128> vertices{};
    std::array<uint32_t, 1024> eud{}, images{};
    std::array<uint32_t, 256> samplers{};
};
static bool testRead(void *ctx, uint64_t address, void *out, uint64_t size) {
    auto &m = *static_cast<TestMemory *>(ctx);
    auto copy = [&](uint64_t base, const void *src, size_t len) {
        if (address < base || address - base > len || size > len - (address - base)) return false;
        std::memcpy(out, static_cast<const uint8_t *>(src) + (address - base), size);
        return true;
    };
    return copy(0x1000000, m.fetch.data(), m.fetch.size()) ||
           copy(0x2000000, m.vertices.data(), sizeof(m.vertices)) ||
           copy(0x3000000, m.eud.data(), sizeof(m.eud)) ||
           copy(0x100000, m.eud.data(), sizeof(m.eud)) ||
           copy(0x200000, m.images.data(), sizeof(m.images)) ||
           copy(0x300000, m.samplers.data(), sizeof(m.samplers));
}
int main(int argc, char **argv) try {
    if (argc != 7) throw std::runtime_error("bank stage id job header code required");
    const bool vertex = std::string(argv[2]) == "vertex";
    if (!vertex && std::string(argv[2]) != "fragment") throw std::runtime_error("stage");
    const uint64_t id = std::stoull(argv[3], nullptr, 16);
    auto job = file(argv[4]), header = file(argv[5]), bytes = file(argv[6]);
    if (bytes.empty() || bytes.size()%4) throw std::runtime_error("invalid code");
    std::vector<uint32_t> code(bytes.size()/4);
    std::memcpy(code.data(), bytes.data(), bytes.size());
    TestMemory memory{};
    std::array<uint32_t, 16> ud{};
    std::vector<uint32_t> hw(0xd000);
    std::vector<unsigned> images;
    unsigned count = 0;
    if (vertex) {
        if (job.size() < 112 || std::memcmp(job.data(), "G3SB", 4) || u32(job,4)!=3) throw std::runtime_error("VS job");
        count = u32(job, 32);
        const auto fetchWords = u32(job, 36), ext = u32(job, 40), resources = u32(job, 44);
        if (count > 12 || fetchWords > 256 || resources > 64 || job.size() != 112 + 4*(fetchWords+resources))
            throw std::runtime_error("VS sizes");
        for (unsigned i = 0; i < 16; ++i) {
            memory.vertices[4*i] = 0x20000;
            memory.vertices[4*i+1] = 16u << 16;
            memory.vertices[4*i+2] = 65536;
            memory.vertices[4*i+3] = u32(job, 48 + 4*i);
        }
        std::memcpy(memory.fetch.data(), job.data() + 112 + 4*resources, 4*fetchWords);
        if (count) { ud.at(u32(job,24)) = 0x1000000; ud.at(u32(job,28)) = 0x2000000; }
        if (ext != 255) ud.at(ext) = 0x3000000;
        for (unsigned i = 0; i < resources; ++i) {
            const auto item = u32(job,112+4*i), reg = item & 255, stride = item >> 24;
            uint32_t *dst = reg < 16 ? ud.data() + reg : memory.eud.data() + reg - 16;
            if (stride!=16 && stride!=48 && stride!=64) throw std::runtime_error("VS stride");
            const bool record = stride != 16;
            dst[0] = 0x4000000; dst[1] = stride << 16; dst[2] = 4096/stride; dst[3] = record ? 0x27204 : 0x77fac;
        }
        hw[0x2c4a] = u32(job,16); hw[0x2c4b] = u32(job,20);
    } else {
        constexpr size_t prefix = 16 + 16*4 + 32*4;
        constexpr size_t sampler = prefix + 2*4096;
        if (header.size() < 60 || job.size() != sampler + 1024 || std::memcmp(job.data(), "G3SF", 4))
            throw std::runtime_error("PS job");
        for (unsigned i = 0; i < 16; ++i) ud[i] = u32(job,16 + 4*i);
        for (unsigned i = 0; i < 1024; ++i) {
            memory.eud[i] = u32(job,prefix+4*i); memory.images[i] = u32(job,prefix+4096+4*i);
        }
        for (unsigned i = 0; i < 256; ++i) memory.samplers[i] = u32(job,sampler+4*i);
        const auto inputs = u32(header,40) & 63;
        hw[0x2c0a] = u32(header,16); hw[0x2c0b] = u32(header,20);
        hw[0xa1b1] = 31 << 1; hw[0xa1b3] = u32(header,32); hw[0xa1b4] = u32(header,36);
        hw[0xa1b6] = inputs; hw[0xa1b8] = u32(header,44); hw[0xa1c4] = u32(header,24);
        hw[0xa1c5] = u32(header,28); hw[0xa202] = 0x10; hw[0xa203] = u32(header,48);
        hw[0xa2f8] = u32(job,12);
        for (unsigned i = 0; i < inputs; ++i) hw[0xa191+i] = u32(job,16 + 16*4 + 4*i);
        const unsigned color = u32(job,8);
        bool first = false;
        for (unsigned i = 0; i < 8; ++i) {
            if (color == 2 || !((u32(header,28) >> (4*i)) & 15) || (color >= 3 && first)) continue;
            first = true; hw[0xa08e] |= 15u << (4*i); hw[0xa318+15*i] = 0x1000;
            hw[0xa31c+15*i] = 0x28828 | ((color == 1 || color == 4) ? 6u << 8 : 0);
        }
        for (unsigned i = 0; i < header[3]; ++i) {
            unsigned at = 60 + 4*i, kind = header.at(at), reg = header.at(at+2), flags = header.at(at+3);
            if (kind == 0 && (flags & 1)) {
                images.push_back(reg);
            }
        }
    }
    gcn_profile profile{};
    gcn_profile_default_metal(&profile); profile.supports_depth_clip_control = true;
    gcn_runtime_info rt{};
    const auto hwstage = vertex ? GCN_HW_VS : GCN_HW_PS;
    const auto swstage = vertex ? GCN_SW_VERTEX : GCN_SW_FRAGMENT;
    if (!gcn_runtime_info_from_regs(hw.data(), hw.size(), hwstage, swstage, &profile, &rt))
        throw std::runtime_error("invalid synthetic runtime");
    gcn_compile_desc desc{};
    desc.hw_stage = hwstage; desc.sw_stage = swstage; desc.code = code.data();
    desc.code_size = static_cast<uint32_t>(bytes.size()); desc.hash = id;
    desc.runtime = &rt; desc.read_guest = testRead; desc.read_ctx = &memory;
    std::copy(ud.begin(), ud.end(), desc.user_data);
    int fd = open(argv[1], O_RDONLY);
    struct stat st{};
    if (fd < 0 || fstat(fd, &st)) throw std::runtime_error("bank");
    G3PrebakeIndex bank;
    if (!bank.load(fd, 0, st.st_size)) throw std::runtime_error("bank index");
    close(fd);
    auto hit = [&](uint64_t key, bool vert) {
        Translation t{}; t.id = key; t.vertex = vert;
        return restore(bank, desc, t, false);
    };
    if (!hit(id, vertex)) throw std::runtime_error("candidate not restored for matching fixture");
    if (!vertex) {
        // Exercise the routing tag independently of the AIR layout verifier.
        auto &kind = bank.objects.at(0).vertex;
        kind = G3PrebakeIndex::SingleFragment;
        Translation single{};
        single.id = id;
        if (hit(id,false) || !restore(bank,desc,single,true) || !single.singleSampleLibrary)
            throw std::runtime_error("single-sample Metal library crossed sample modes");
        kind = G3PrebakeIndex::Fragment;
    }
    code.back() ^= 1;
    if (hit(id, vertex)) throw std::runtime_error("mutated program accepted");
    code.back() ^= 1;
    if (hit(0, vertex) || hit(id, !vertex)) throw std::runtime_error("wrong identity or stage accepted");
    if (vertex) {
        auto saved = rt.vs.clip_disable; rt.vs.clip_disable = !saved;
        if (hit(id, true)) throw std::runtime_error("VS runtime mutation accepted");
        rt.vs.clip_disable = saved;
        if (count) {
            unsigned slot = 0;
            while (slot < 16 && memory.vertices[4*slot+3] == 0x77200) ++slot;
            if (slot == 16) throw std::runtime_error("missing candidate vertex descriptor");
            auto old = memory.vertices[4*slot+3]; memory.vertices[4*slot+3] = 0;
            if (hit(id, true)) throw std::runtime_error("VS descriptor mutation accepted");
            memory.vertices[4*slot+3] = old;
            // Change the destination VGPR of one synthetic fetch load. The
            // live compatibility check must reparse the current fetch shader,
            // not trust the layout serialized with the candidate.
            bool changed = false;
            for (size_t pos = 0; pos + 8 <= memory.fetch.size(); pos += 4) {
                uint32_t word;
                std::memcpy(&word, memory.fetch.data() + pos, 4);
                if ((word & 0xfff00000u) != 0xe0000000u) continue;
                uint32_t next;
                std::memcpy(&next, memory.fetch.data() + pos + 4, 4);
                uint32_t altered = next ^ 0x100u;
                std::memcpy(memory.fetch.data() + pos + 4, &altered, 4);
                if (hit(id, true)) throw std::runtime_error("VS fetch mutation accepted");
                std::memcpy(memory.fetch.data() + pos + 4, &next, 4);
                changed = true;
                break;
            }
            if (!changed) throw std::runtime_error("no synthetic vertex fetch load");
        }
    } else {
        auto saved = rt.fs.num_samples; rt.fs.num_samples = saved == 1 ? 2 : 1;
        if (hit(id, false)) throw std::runtime_error("PS runtime mutation accepted");
        rt.fs.num_samples = saved;
        for (unsigned reg : images) {
            uint32_t *image = reg < 16 ? desc.user_data + reg : memory.eud.data() + reg - 16;
            auto old = image[3]; image[3] = (old & 0x0fffffff) | 0xa0000000;
            const bool accepted = hit(id, false);
            image[3] = old;
            std::cout << " image3d=" << (accepted ? "accepted" : "rejected");
        }
    }
    std::cout << " match=yes code/identity/stage/runtime=rejected\n";
    return 0;
} catch (const std::exception &error) {
    std::cerr << error.what() << "\n";
    return 1;
}
