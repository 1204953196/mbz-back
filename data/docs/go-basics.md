# Go 后端开发实战

## Go 语言基础

Go 是静态编译型语言，天生支持并发，构建产物为单一可执行文件。

### 变量与类型

```go
name := "mbz"
age := 18
```

短变量声明只在函数体内可用。

### 函数

Go 函数支持多返回值与命名返回值。

```go
func divmod(a, b int) (int, error) {
	if b == 0 {
		return 0, errors.New("division by zero")
	}
	return a / b, nil
}
```

## 并发编程

### goroutine

goroutine 是 Go 的轻量级并发单元。

```go
go func() {
	println("hello")
}()
```

### channel

channel 用于 goroutine 间通信与同步。

```go
ch := make(chan int)
go func() { ch <- 1 }()
v := <-ch
```
