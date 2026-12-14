#import <Foundation/Foundation.h>
#import <Metal/Metal.h>
#include <cstdlib>
#include <cstring>
#include <stdio.h>

// Standalone offline renderer. Shader returns display-referred RGBA8 (RGB in Rec.709).
struct Frame {
    uint32_t w, h, index, total;
    float time, fps, exposure, pad;
};
static int fail(NSString *msg) {
    fprintf(stderr, "%s\n", [msg UTF8String]);
    return 2;
}
int main(int argc, const char **argv) {
    @autoreleasepool {
        bool textured = argc == 12;
        if (argc != 9 && !textured)
            return fail(@"expected shader width height fps start count total samples");
        int w = atoi(argv[2]), h = atoi(argv[3]), fps = atoi(argv[4]), start = atoi(argv[5]),
            count = atoi(argv[6]), total = atoi(argv[7]), samples = atoi(argv[8]);
        if (w <= 0 || h <= 0 || w > 8192 || h > 8192 || fps <= 0 || count <= 0 || start < 0 ||
            total < start + count || samples <= 0 || samples > 32)
            return fail(@"invalid range");
        id<MTLDevice> gpu = MTLCreateSystemDefaultDevice();
        if (!gpu)
            return fail(@"Metal unavailable");
        NSError *err = nil;
        NSString *src = [NSString stringWithContentsOfFile:[NSString stringWithUTF8String:argv[1]]
                                                  encoding:NSUTF8StringEncoding
                                                     error:&err];
        if (!src)
            return fail(err.localizedDescription);
        NSString *prefix = @"#include <metal_stdlib>\nusing namespace metal;\nstruct Frame { uint "
                           @"w,h,index,total; float time,fps,exposure,pad; };\nusing "
                           @"Atlas=texture2d<float,access::sample>;\n";
        NSString *suffix = [NSString
            stringWithFormat:
                @"\nkernel void paintCut(device uchar4 *out[[buffer(0)]],constant Frame "
                @"&f[[buffer(1)]]%@,uint2 i[[thread_position_in_grid]]){\n"
                 "if(i.x>=f.w||i.y>=f.h)return;\n"
                 "float3 c=0.0;constexpr uint samples=%d;\n"
                 "for(uint j=0;j<samples;j++){Frame "
                 "k=f;k.pad=float(j);k.time=max(0.0f,f.time+f.exposure*((float(j)+0.5f)/"
                 "float(samples)-0.5f)/f.fps);"
                 "c+=shade(float2(i)+0.5f,k%@);}\n"
                 "out[i.y*f.w+i.x]=uchar4(uchar3(clamp(c*255.0f/float(samples)+0.5f,0.0f,255.0f)),255);}\n",
                textured ? @",Atlas tex[[texture(0)]]" : @"", samples, textured ? @",tex" : @""];
        id<MTLLibrary> lib =
            [gpu newLibraryWithSource:[[prefix stringByAppendingString:src] stringByAppendingString:suffix]
                              options:nil
                                error:&err];
        if (!lib)
            return fail(err.localizedDescription);
        id<MTLComputePipelineState> pipe =
            [gpu newComputePipelineStateWithFunction:[lib newFunctionWithName:@"paintCut"] error:&err];
        if (!pipe)
            return fail(err.localizedDescription);
        id<MTLCommandQueue> q = [gpu newCommandQueue];
        id<MTLTexture> atlas = nil;
        if (textured) {
            int tw = atoi(argv[10]), th = atoi(argv[11]);
            if (tw < 1 || th < 1 || tw > 8192 || th > 8192)
                return fail(@"invalid atlas dimensions");
            NSData *srcData = [NSData dataWithContentsOfFile:[NSString stringWithUTF8String:argv[9]]];
            if (!srcData || srcData.length != 4 * size_t(tw) * th)
                return fail(@"invalid texture data");
            MTLTextureDescriptor *spec =
                [MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatRGBA8Unorm
                                                                   width:tw
                                                                  height:th
                                                               mipmapped:NO];
            spec.usage = MTLTextureUsageShaderRead;
            spec.storageMode = MTLStorageModeShared;
            atlas = [gpu newTextureWithDescriptor:spec];
            if (!atlas)
                return fail(@"texture allocation failed");
            [atlas replaceRegion:MTLRegionMake2D(0, 0, tw, th)
                     mipmapLevel:0
                       withBytes:srcData.bytes
                     bytesPerRow:size_t(tw) * 4];
        }
        const size_t bytes = size_t(w) * h * 4;
        id<MTLBuffer> b = [gpu newBufferWithLength:bytes options:MTLResourceStorageModeShared];
        if (!b || !q)
            return fail(@"GPU buffer allocation failed");
        for (int i = start; i < start + count; i++) {
            @autoreleasepool {
                Frame f = {(uint32_t)w,    (uint32_t)h, (uint32_t)i, (uint32_t)total,
                           float(i) / fps, float(fps),  .50f,        0.f};
                id<MTLCommandBuffer> cb = [q commandBuffer];
                id<MTLComputeCommandEncoder> enc = [cb computeCommandEncoder];
                [enc setComputePipelineState:pipe];
                [enc setBuffer:b offset:0 atIndex:0];
                [enc setBytes:&f length:sizeof(f) atIndex:1];
                if (textured)
                    [enc setTexture:atlas atIndex:0];
                [enc dispatchThreads:MTLSizeMake(w, h, 1) threadsPerThreadgroup:MTLSizeMake(16, 8, 1)];
                [enc endEncoding];
                [cb commit];
                [cb waitUntilCompleted];
                if (cb.status != MTLCommandBufferStatusCompleted)
                    return fail(cb.error.localizedDescription);
                if (fwrite(b.contents, 1, bytes, stdout) != bytes)
                    return 3;
            }
        }
        return 0;
    }
}
