// Max-load soak for a Tesla V100 (sm_70) or any CUDA card: cublas GEMM loop.
// Build: nvcc -O3 -arch=sm_70 -o stress gpu-max-load-stress.cu -lcublas
// Run:   ./stress 4096 600 fp64|fp32|mixed
// Pair it with gpu-telemetry-sample.sh so clocks/temps/power land in a CSV.
//
// fp64  -> hottest on V100 (1:2 FP64:FP32), ~155 W of a 250 W cap, ~6930 GFLOPS
// fp32  -> TF32 tensor cores, probes the power ceiling FP64 cannot reach
// mixed -> both per iteration, closest thing to a worst-case TDP soak
#include <cublas_v2.h>
#include <cuda_runtime.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

#define CK(x) do { cudaError_t e=(x); if(e!=cudaSuccess){printf("CUDA err %s at %d\n",cudaGetErrorString(e),__LINE__);exit(1);} } while(0)
#define CB(x) do { cublasStatus_t s=(x); if(s!=CUBLAS_STATUS_SUCCESS){printf("CUBLAS err %d at %d\n",(int)s,__LINE__);exit(1);} } while(0)

static double now(void){ struct timespec t; clock_gettime(CLOCK_MONOTONIC,&t); return t.tv_sec + t.tv_nsec/1e9; }

int main(int argc, char **argv) {
    int n = argc > 1 ? atoi(argv[1]) : 4096;
    int secs = argc > 2 ? atoi(argv[2]) : 600;
    const char *mode = argc > 3 ? argv[3] : "fp64";

    double alpha = 1.0, beta = 0.0;
    float falpha = 1.0f, fbeta = 0.0f;

    // Declare typed pointers: void* does not convert implicitly to cublasXgemm's
    // const double*/double* arguments and nvcc rejects the build.
    double *A, *B, *C;
    size_t bytes = (size_t)n * n * sizeof(double);   // fp32 reuses the same arena
    CK(cudaMalloc((void**)&A, bytes));
    CK(cudaMalloc((void**)&B, bytes));
    CK(cudaMalloc((void**)&C, bytes));
    CK(cudaMemset(A, 0x3f, bytes));
    CK(cudaMemset(B, 0x3f, bytes));
    CK(cudaMemset(C, 0, bytes));

    cublasHandle_t h; CB(cublasCreate(&h));
    if (!strcmp(mode, "fp32") || !strcmp(mode, "mixed"))
        CB(cublasSetMathMode(h, CUBLAS_TF32_TENSOR_OP_MATH));

    int do64 = strcmp(mode, "fp32") != 0;
    int do32 = strcmp(mode, "fp64") != 0;
    double flops = 2.0 * n * n * n * ((do64 ? 1 : 0) + (do32 ? 1 : 0));

    double t0 = now(), tlast = t0;
    long it = 0, it_last = 0;
    printf("n=%d mode=%s dur=%ds\n", n, mode, secs); fflush(stdout);

    while (now() - t0 < secs) {
        if (do64)
            CB(cublasDgemm(h, CUBLAS_OP_N, CUBLAS_OP_N, n, n, n, &alpha, A, n, B, n, &beta, C, n));
        if (do32)
            CB(cublasSgemm(h, CUBLAS_OP_N, CUBLAS_OP_N, n, n, n, &falpha, (float*)A, n, (float*)B, n, &fbeta, (float*)C, n));
        CK(cudaDeviceSynchronize());
        it++;
        double t = now();
        if (t - tlast >= 10.0) {
            // Rate comes from the ITERATION DELTA of this window. Dividing flops
            // by the window length alone assumes one iteration per window and
            // prints ~13 GFLOPS on a healthy 6900 GFLOPS card.
            double gf = flops * (it - it_last) / (t - tlast) / 1e9;
            printf("t=%6.0fs it=%4ld %8.1f GFLOPS\n", t - t0, it, gf);
            fflush(stdout);
            tlast = t; it_last = it;
        }
    }
    double dt = now() - t0;
    printf("DONE %ld iters in %.1fs -> %.1f GFLOPS avg\n", it, dt, flops * it / dt / 1e9);
    cublasDestroy(h); cudaFree(A); cudaFree(B); cudaFree(C);
    return 0;
}
